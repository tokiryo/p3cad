#!/usr/bin/env python3
"""Sole Plasticity 26.2.7 MCP (`plasticity-codemode 0.1.0`) boundary for viewer/.

Responsibilities isolated in this single module:
1. JSON-RPC HTTP transport to local Plasticity MCP (`http://127.0.0.1:8982/mcp`),
   with in-process serialization and polite backoff when Plasticity is busy.
2. Read-only scene hierarchy, visibility (`hidden` / `invisible`), and tessellation queries
   strictly enforced with `preview: true` so open documents, undo stacks, and
   `revision` / `contentRevision` never mutate.
3. Single unit-conversion boundary: Plasticity kernel (`m`, `rad`) <-> Viewer (`mm`, `deg`).
4. Direct `render.facetFaces` -> `cegis-viewer-mesh-v1` conversion (including
   segment-pair chaining for `EdgeBuffers.positions` and tangent/sharp convexity classification),
   plus guaranteed temporary file cleanup whenever preview `.plasticity` / `.step` I/O is used.
5. Explicit `expectedRevision` optimistic locking and `ev.faults` reporting for any
   opt-in viewport sync or checked action.
"""

from __future__ import annotations

import collections
import functools
import gzip
import hashlib
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Sequence, Tuple

DEFAULT_PLASTICITY_MCP_URL = "http://127.0.0.1:8982/mcp"
MESH_FORMAT_TAG = "cegis-viewer-mesh-v1"
REQUIRED_MESH_KEYS = ("positions", "normals", "indices", "faces", "edges")

# ============================================================================
# 1. Single Unit-Conversion Boundary (Kernel: m / rad  <->  Viewer: mm / deg)
# ============================================================================

M_TO_MM: float = 1000.0
MM_TO_M: float = 0.001
RAD_TO_DEG: float = 180.0 / math.pi
DEG_TO_RAD: float = math.pi / 180.0


def meters_to_mm(value_m: float) -> float:
    return float(value_m) * M_TO_MM


def mm_to_meters(value_mm: float) -> float:
    return float(value_mm) * MM_TO_M


def rad_to_deg(value_rad: float) -> float:
    return float(value_rad) * RAD_TO_DEG


def deg_to_rad(value_deg: float) -> float:
    return float(value_deg) * DEG_TO_RAD


def flat_xyz_m_to_mm(coords_m: Sequence[float]) -> List[float]:
    return [float(v) * M_TO_MM for v in coords_m]


def vec3_m_to_mm(vec_m: Sequence[float]) -> List[float]:
    return [
        float(vec_m[0]) * M_TO_MM,
        float(vec_m[1]) * M_TO_MM,
        float(vec_m[2]) * M_TO_MM,
    ]


def camera_mm_to_plasticity_capture(camera_mm: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Convert viewer camera metadata (mm / deg) into Plasticity `capture({ camera })` (m)."""
    if not isinstance(camera_mm, dict):
        return None
    pos = camera_mm.get("position")
    tgt = camera_mm.get("target")
    up = camera_mm.get("up")
    if (
        not isinstance(pos, list)
        or len(pos) != 3
        or not isinstance(tgt, list)
        or len(tgt) != 3
    ):
        return None
    dx = float(pos[0]) - float(tgt[0])
    dy = float(pos[1]) - float(tgt[1])
    dz = float(pos[2]) - float(tgt[2])
    dist_mm = math.hypot(dx, dy, dz)
    if dist_mm > 1e-9:
        direction = [dx / dist_mm, dy / dist_mm, dz / dist_mm]
    else:
        direction = [0.75, -1.05, 0.72]
        n = math.hypot(direction[0], direction[1], direction[2])
        direction = [c / n for c in direction]
    out: Dict[str, Any] = {
        "direction": [round(c, 6) for c in direction],
        "target": [round(mm_to_meters(float(c)), 7) for c in tgt],
        "distance": round(mm_to_meters(dist_mm), 7),
        "projection": "orthographic" if bool(camera_mm.get("ortho")) else "perspective",
    }
    if isinstance(up, list) and len(up) == 3:
        out["up"] = [round(float(c), 6) for c in up]
    if camera_mm.get("fov") is not None:
        out["fov_deg"] = float(camera_mm["fov"])
        out["fov_rad"] = round(deg_to_rad(float(camera_mm["fov"])), 6)
    return out


# ============================================================================
# 2. Exceptions & Mesh Contract Validation
# ============================================================================


class PlasticityMCPError(RuntimeError):
    """Base error raised when Plasticity MCP communication or execution fails."""


class PlasticityUnavailableError(PlasticityMCPError):
    """The Plasticity endpoint could not be reached."""


class PlasticityBusyError(PlasticityMCPError):
    """Raised when Plasticity is busy running another command after retries."""


class PlasticityRevisionMismatchError(PlasticityMCPError):
    """Raised when an `expectedRevision` optimistic lock check fails."""


SURFACE_CLASS_NAMES: Dict[int, str] = {
    4001: "plane",
    4002: "cylinder",
    4003: "cone",
    4004: "sphere",
    4005: "torus",
    4006: "bsurface",
    4007: "blendsurface",
    4008: "offsetsurface",
    4010: "sweptsurface",
    4011: "foreignsurface",
}

CURVE_CLASS_NAMES: Dict[int, str] = {
    3001: "line",
    3002: "circle",
    3003: "ellipse",
    3004: "icurve",
    3005: "bcurve",
    3006: "spcurve",
    3007: "foreigncurve",
    3009: "trimmedcurve",
}

SMOOTH_EDGE_CONVEXITIES = frozenset({23590, 23591, 23592, 23593, 23594})
CONVEX_EDGE_CONVEXITIES = frozenset({23595, 23597})
CONCAVE_EDGE_CONVEXITIES = frozenset({23596, 23598})


def classify_edge_convexity(code: int) -> str:
    if code in SMOOTH_EDGE_CONVEXITIES:
        return "tangent"
    if code in CONVEX_EDGE_CONVEXITIES:
        return "convex"
    if code in CONCAVE_EDGE_CONVEXITIES:
        return "concave"
    return "sharp"


def validate_and_normalize_mesh(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Validate that a mesh dict satisfies the `cegis-viewer-mesh-v1` contract."""
    if not isinstance(payload, dict):
        raise ValueError("Mesh payload must be a JSON object")
    for key in REQUIRED_MESH_KEYS:
        if key not in payload or not isinstance(payload[key], list):
            raise ValueError(f"Mesh payload missing required list field '{key}'")

    positions = payload["positions"]
    normals = payload["normals"]
    indices = payload["indices"]
    if len(positions) % 3 != 0:
        raise ValueError(f"'positions' length ({len(positions)}) must be divisible by 3")
    if len(normals) != len(positions):
        raise ValueError(
            f"'normals' length ({len(normals)}) must match 'positions' length ({len(positions)})"
        )
    if len(indices) % 3 != 0:
        raise ValueError(f"'indices' length ({len(indices)}) must be divisible by 3")

    out = dict(payload)
    out.setdefault("format", MESH_FORMAT_TAG)
    if (
        not isinstance(out.get("bbox_min"), list)
        or len(out["bbox_min"]) != 3
        or not isinstance(out.get("bbox_max"), list)
        or len(out["bbox_max"]) != 3
    ):
        if positions:
            xs = positions[0::3]
            ys = positions[1::3]
            zs = positions[2::3]
            out["bbox_min"] = [float(min(xs)), float(min(ys)), float(min(zs))]
            out["bbox_max"] = [float(max(xs)), float(max(ys)), float(max(zs))]
        else:
            out["bbox_min"] = [0.0, 0.0, 0.0]
            out["bbox_max"] = [0.0, 0.0, 0.0]
    return out


def _cegitsu_binary() -> Path:
    """Find the native engine offline. Only explicit MCP setup may download it."""
    override = os.environ.get("CEGITSU_BIN") or os.environ.get("CEGITSU_LOCAL_BIN")
    if override:
        return Path(override).expanduser().resolve()
    arch = platform.machine().lower()
    arch = {"aarch64": "arm64", "amd64": "x86_64", "x64": "x86_64"}.get(arch, arch)
    if sys.platform == "darwin":
        root = Path.home() / "Library" / "Caches"
        system = "darwin"
    elif sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        system = "windows"
    else:
        root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        system = "linux"
    cache = Path(os.environ.get("CEGITSU_CACHE_DIR") or root / "cegitsu").expanduser()
    tag = os.environ.get("CEGITSU_RELEASE_TAG") or "v0.1.0"
    exe = "cegitsu.exe" if system == "windows" else "cegitsu"
    return cache / "bin" / tag / f"{system}-{arch}" / exe


def _cegitsu_step_mesh(source: Path) -> Dict[str, Any]:
    binary = _cegitsu_binary()
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise PlasticityUnavailableError(
            "Plasticity is unavailable. Set up Cegitsu MCP in Settings > General > Connections on the host to open STEP files."
        )
    output = source.with_name("viewer-mesh.json")
    try:
        result = subprocess.run(
            [str(binary), "export-viewer-mesh", "--in", str(source), "--out", str(output)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=90, cwd=source.parent,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Cegitsu timed out while reading the STEP file.") from exc
    if result.returncode or not output.is_file():
        raise ValueError("Cegitsu could not convert this STEP file.")
    mesh = validate_and_normalize_mesh(json.loads(output.read_bytes()))
    if mesh["format"] != MESH_FORMAT_TAG or not mesh["positions"] or not mesh["indices"]:
        raise ValueError("Cegitsu returned an empty or unsupported mesh.")
    return mesh


def chain_edge_segments_mm(
    seg_coords_mm: Sequence[float],
    tol_mm: float = 1e-4,
) -> Tuple[List[float], float]:
    """Convert `EdgeBuffers.positions` segment pairs (in mm) into an ordered polyline."""
    n = len(seg_coords_mm)
    if n < 6:
        return [float(v) for v in seg_coords_mm], 0.0

    seg_count = n // 6
    segments: List[Tuple[Tuple[float, float, float], Tuple[float, float, float]]] = []
    total_len = 0.0
    for s in range(seg_count):
        base = s * 6
        a = (
            float(seg_coords_mm[base]),
            float(seg_coords_mm[base + 1]),
            float(seg_coords_mm[base + 2]),
        )
        b = (
            float(seg_coords_mm[base + 3]),
            float(seg_coords_mm[base + 4]),
            float(seg_coords_mm[base + 5]),
        )
        total_len += math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2])
        segments.append((a, b))

    if len(segments) == 1:
        a0, b0 = segments[0]
        return [a0[0], a0[1], a0[2], b0[0], b0[1], b0[2]], total_len

    tol2 = tol_mm * tol_mm

    def _same(p: Tuple[float, float, float], q: Tuple[float, float, float]) -> bool:
        dx = p[0] - q[0]
        dy = p[1] - q[1]
        dz = p[2] - q[2]
        return (dx * dx + dy * dy + dz * dz) <= tol2

    chain: Deque[Tuple[float, float, float]] = collections.deque([segments[0][0], segments[0][1]])
    remaining: Deque[Tuple[Tuple[float, float, float], Tuple[float, float, float]]] = collections.deque(
        segments[1:]
    )

    while remaining:
        progressed = False
        rem_len = len(remaining)
        for _ in range(rem_len):
            a, b = remaining.popleft()
            tail = chain[-1]
            head = chain[0]
            if _same(tail, a):
                chain.append(b)
                progressed = True
            elif _same(head, b):
                chain.appendleft(a)
                progressed = True
            elif _same(tail, b):
                chain.append(a)
                progressed = True
            elif _same(head, a):
                chain.appendleft(b)
                progressed = True
            else:
                remaining.append((a, b))
        if not progressed:
            a, b = remaining.popleft()
            chain.append(a)
            chain.append(b)

    flat: List[float] = []
    for pt in chain:
        flat.extend((round(pt[0], 6), round(pt[1], 6), round(pt[2], 6)))
    return flat, round(total_len, 6)


def convert_raw_body_facet_to_viewer_mesh(
    raw_body: Dict[str, Any],
    *,
    revision: str,
    content_revision: str,
) -> Dict[str, Any]:
    """Convert one raw Plasticity CodeMode body bundle (in meters) into `cegis-viewer-mesh-v1` (in mm)."""
    raw_pos_m = raw_body.get("positions") or []
    raw_nrm = raw_body.get("normals") or []
    raw_idx = raw_body.get("indices") or []

    positions_mm = [round(meters_to_mm(v if v is not None else 0.0), 6) for v in raw_pos_m]
    if len(raw_nrm) == len(positions_mm):
        normals = [round(float(v), 6) if v is not None else 0.0 for v in raw_nrm]
    else:
        normals = [0.0, 0.0, 1.0] * (len(positions_mm) // 3)
    indices = [int(i) for i in raw_idx if i is not None]

    raw_bbox_m = raw_body.get("bbox")
    if isinstance(raw_bbox_m, list) and len(raw_bbox_m) == 6 and all(v is not None for v in raw_bbox_m):
        bbox_min = [
            round(meters_to_mm(raw_bbox_m[0]), 6),
            round(meters_to_mm(raw_bbox_m[1]), 6),
            round(meters_to_mm(raw_bbox_m[2]), 6),
        ]
        bbox_max = [
            round(meters_to_mm(raw_bbox_m[3]), 6),
            round(meters_to_mm(raw_bbox_m[4]), 6),
            round(meters_to_mm(raw_bbox_m[5]), 6),
        ]
    elif positions_mm:
        xs = positions_mm[0::3]
        ys = positions_mm[1::3]
        zs = positions_mm[2::3]
        bbox_min = [float(min(xs)), float(min(ys)), float(min(zs))]
        bbox_max = [float(max(xs)), float(max(ys)), float(max(zs))]
    else:
        bbox_min = [0.0, 0.0, 0.0]
        bbox_max = [0.0, 0.0, 0.0]

    face_runtime_ids = [int(x) for x in (raw_body.get("faceIds") or [])]
    face_stable_ids = [int(x) for x in (raw_body.get("faceStableIds") or [])]
    face_groups = [int(x) for x in (raw_body.get("faceGroups") or [])]
    face_bboxes_m = raw_body.get("faceBboxes") or []
    face_geom_classes = [int(x) for x in (raw_body.get("faceGeomClasses") or [])]

    used_face_ids = set()
    runtime_to_viewer_face_id: Dict[int, int] = {}
    faces_out: List[Dict[str, Any]] = []
    num_faces = len(face_runtime_ids)

    for fi in range(num_faces):
        rt_id = face_runtime_ids[fi]
        st_id = face_stable_ids[fi] if fi < len(face_stable_ids) else 0
        chosen_id = st_id if (st_id > 0 and st_id not in used_face_ids) else (fi + 1)
        while chosen_id in used_face_ids:
            chosen_id += 1
        used_face_ids.add(chosen_id)
        runtime_to_viewer_face_id[rt_id] = chosen_id

        idx_start = face_groups[2 * fi] if (2 * fi + 1) < len(face_groups) else 0
        idx_count = face_groups[2 * fi + 1] if (2 * fi + 1) < len(face_groups) else 0
        tri_start = idx_start // 3
        tri_count = idx_count // 3

        if (6 * fi + 5) < len(face_bboxes_m) and all(
            face_bboxes_m[6 * fi + k] is not None for k in range(6)
        ):
            cx = round(meters_to_mm(0.5 * (float(face_bboxes_m[6 * fi]) + float(face_bboxes_m[6 * fi + 3]))), 6)
            cy = round(meters_to_mm(0.5 * (float(face_bboxes_m[6 * fi + 1]) + float(face_bboxes_m[6 * fi + 4]))), 6)
            cz = round(meters_to_mm(0.5 * (float(face_bboxes_m[6 * fi + 2]) + float(face_bboxes_m[6 * fi + 5]))), 6)
            center = [cx, cy, cz]
        else:
            center = [0.0, 0.0, 0.0]

        fn = [0.0, 0.0, 1.0]
        if tri_count > 0 and idx_start < len(indices):
            vi = indices[idx_start] * 3
            if vi + 2 < len(normals):
                nx, ny, nz = normals[vi], normals[vi + 1], normals[vi + 2]
                nlen = math.hypot(nx, ny, nz)
                if nlen > 1e-9:
                    fn = [round(nx / nlen, 6), round(ny / nlen, 6), round(nz / nlen, 6)]

        gclass = face_geom_classes[fi] if fi < len(face_geom_classes) else 0
        faces_out.append(
            {
                "id": chosen_id,
                "stable_id": st_id,
                "runtime_id": rt_id,
                "kind": SURFACE_CLASS_NAMES.get(gclass, "surface"),
                "tri_start": tri_start,
                "tri_count": tri_count,
                "center": center,
                "normal": fn,
                "semantic_tags": [],
            }
        )

    edge_runtime_ids = [int(x) for x in (raw_body.get("edgeIds") or [])]
    edge_stable_ids = [int(x) for x in (raw_body.get("edgeStableIds") or [])]
    edge_groups = [int(x) for x in (raw_body.get("edgeGroups") or [])]
    edge_pos_m = raw_body.get("edgePositions") or []
    edge_convexities = [int(x) for x in (raw_body.get("edgeConvexities") or [])]
    edge_geom_classes = [int(x) for x in (raw_body.get("edgeGeomClasses") or [])]
    edge_adj_faces = [int(x) for x in (raw_body.get("edgeFaces") or [])]
    edge_adj_offsets = [int(x) for x in (raw_body.get("edgeFaceOffsets") or [])]

    used_edge_ids = set()
    edges_out: List[Dict[str, Any]] = []
    num_edges = len(edge_runtime_ids)

    for ei in range(num_edges):
        rt_eid = edge_runtime_ids[ei]
        st_eid = edge_stable_ids[ei] if ei < len(edge_stable_ids) else 0
        chosen_eid = st_eid if (st_eid > 0 and st_eid not in used_edge_ids) else (ei + 1)
        while chosen_eid in used_edge_ids:
            chosen_eid += 1
        used_edge_ids.add(chosen_eid)

        p_start = edge_groups[2 * ei] if (2 * ei + 1) < len(edge_groups) else 0
        p_count = edge_groups[2 * ei + 1] if (2 * ei + 1) < len(edge_groups) else 0
        seg_mm = flat_xyz_m_to_mm([v if v is not None else 0.0 for v in edge_pos_m[p_start : p_start + p_count]])
        polyline_mm, length_mm = chain_edge_segments_mm(seg_mm)

        adj_viewer_faces: List[int] = []
        if ei + 1 < len(edge_adj_offsets):
            f0 = edge_adj_offsets[ei]
            f1 = edge_adj_offsets[ei + 1]
            for rf in edge_adj_faces[f0:f1]:
                vf = runtime_to_viewer_face_id.get(rf)
                if vf is not None:
                    adj_viewer_faces.append(vf)

        c_code = edge_convexities[ei] if ei < len(edge_convexities) else 0
        e_class = edge_geom_classes[ei] if ei < len(edge_geom_classes) else 0
        edges_out.append(
            {
                "id": chosen_eid,
                "stable_id": st_eid,
                "runtime_id": rt_eid,
                "kind": CURVE_CLASS_NAMES.get(e_class, "curve"),
                "convexity": classify_edge_convexity(c_code),
                "length_mm": length_mm,
                "faces": adj_viewer_faces,
                "points": polyline_mm,
            }
        )

    fault_states = [str(s) for s in (raw_body.get("faultStates") or [])]
    fault_count = len(fault_states)

    mesh_doc: Dict[str, Any] = {
        "format": MESH_FORMAT_TAG,
        "revision": revision,
        "content_revision": content_revision,
        "units": {"length": "mm", "angle": "deg"},
        "oracle_passed": fault_count == 0,
        "fault_count": fault_count,
        "fault_states": fault_states,
        "max_sync_err_mm": 0.0,
        "V": len(positions_mm) // 3,
        "E": len(edges_out),
        "F": len(faces_out),
        "bbox_min": bbox_min,
        "bbox_max": bbox_max,
        "positions": positions_mm,
        "normals": normals,
        "indices": indices,
        "faces": faces_out,
        "edges": edges_out,
    }
    return validate_and_normalize_mesh(mesh_doc)


def build_imported_scene_tree(
    part_entries: Sequence[Dict[str, Any]],
    groups: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Reconstruct nested outliner tree from imported CAD metadata (`groups` + `parent` indices)."""
    group_nodes: List[Dict[str, Any]] = []
    for gi, g in enumerate(groups):
        hidden = bool(g.get("hidden", False))
        invisible = bool(g.get("invisible", False))
        self_vis = not hidden and not invisible
        group_nodes.append(
            {
                "id": f"ig_{gi}",
                "kind": "group",
                "name": str(g.get("name") or f"Group {gi + 1}").strip() or f"Group {gi + 1}",
                "hidden": hidden,
                "invisible": invisible,
                "self_visible": self_vis,
                "effective_visible": self_vis,
                "_parent": int(g.get("parent", -1)) if isinstance(g.get("parent"), int) else -1,
                "children": [],
            }
        )

    roots: List[Dict[str, Any]] = []
    for gi, gnode in enumerate(group_nodes):
        p_idx = gnode["_parent"]
        if 0 <= p_idx < len(group_nodes) and p_idx != gi:
            group_nodes[p_idx]["children"].append(gnode)
        else:
            roots.append(gnode)

    for pe in part_entries:
        hidden = bool(pe.get("hidden", False))
        invisible = bool(pe.get("invisible", False))
        self_vis = not hidden and not invisible
        leaf = {
            "id": str(pe["part_id"]),
            "part_id": str(pe["part_id"]),
            "body_id": int(pe["body_id"]),
            "kind": str(pe.get("body_kind") or "solid"),
            "name": str(pe.get("label") or pe["part_id"]),
            "hidden": hidden,
            "invisible": invisible,
            "self_visible": self_vis,
            "effective_visible": self_vis,
        }
        p_idx = int(pe.get("parent_group_index", -1))
        if 0 <= p_idx < len(group_nodes):
            group_nodes[p_idx]["children"].append(leaf)
        else:
            roots.append(leaf)

    def _finalize(nodes: List[Dict[str, Any]], inherited_vis: bool) -> List[Dict[str, Any]]:
        kind_rank = {"group": 0, "solid": 1, "sheet": 2}
        ordered = sorted(
            enumerate(nodes),
            key=lambda pair: (kind_rank.get(str(pair[1].get("kind") or "solid"), 3), pair[0]),
        )
        cleaned: List[Dict[str, Any]] = []
        for _, n in ordered:
            n.pop("_parent", None)
            eff = inherited_vis and bool(n.get("self_visible", True))
            n["effective_visible"] = eff
            if n["kind"] == "group":
                kids = _finalize(n.get("children") or [], eff)
                if not kids:
                    continue
                n["children"] = kids
            cleaned.append(n)
        return cleaned

    return _finalize(roots, True)


# ============================================================================
# 3. Plasticity MCP HTTP JSON-RPC Client
# ============================================================================


class PlasticityMCPClient:
    """Thread-safe HTTP JSON-RPC client for Plasticity's built-in CodeMode MCP server."""

    def __init__(self, mcp_url: Optional[str] = None, timeout_s: float = 90.0) -> None:
        self.mcp_url = (
            mcp_url
            or os.environ.get("PLASTICITY_MCP_URL", "").strip()
            or DEFAULT_PLASTICITY_MCP_URL
        )
        self.timeout_s = float(timeout_s)
        self._exec_lock = threading.RLock()
        self._req_counter = 0
        self._counter_lock = threading.Lock()

    def _next_id(self) -> int:
        with self._counter_lock:
            self._req_counter += 1
            return self._req_counter

    def _parse_rpc_body(self, raw_bytes: bytes, content_type: str) -> Dict[str, Any]:
        text = raw_bytes.decode("utf-8", errors="replace").strip()
        if "text/event-stream" in content_type.lower() or text.startswith("event:") or text.startswith("data:"):
            last_json: Optional[Dict[str, Any]] = None
            for line in text.splitlines():
                s = line.strip()
                if s.startswith("data:"):
                    payload = s[5:].strip()
                    if payload:
                        last_json = json.loads(payload)
            if last_json is not None:
                return last_json
        return json.loads(text)

    def call_tool(self, tool_name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        rpc_req = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "arguments": arguments or {},
            },
        }
        req = urllib.request.Request(
            self.mcp_url,
            data=json.dumps(rpc_req, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                ctype = resp.headers.get("Content-Type", "application/json")
                parsed = self._parse_rpc_body(resp.read(), ctype)
        except urllib.error.HTTPError as exc:
            raise PlasticityMCPError(f"Plasticity MCP returned HTTP {exc.code}") from exc
        except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
            raise PlasticityUnavailableError(
                f"Cannot connect to Plasticity MCP at {self.mcp_url}: {exc}"
            ) from exc

        if "error" in parsed and parsed["error"]:
            err_obj = parsed["error"]
            msg = err_obj.get("message", str(err_obj)) if isinstance(err_obj, dict) else str(err_obj)
            raise PlasticityMCPError(msg)

        result = parsed.get("result") or {}
        content = result.get("content") or []
        texts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
        joined = "\n".join(t for t in texts if t).strip()
        payload: Dict[str, Any] = {}
        if joined:
            try:
                payload = json.loads(joined)
            except json.JSONDecodeError:
                payload = {"raw_text": joined}

        if result.get("isError") or (isinstance(payload, dict) and payload.get("error")):
            err_msg = str(payload.get("error") or joined or f"Tool {tool_name} failed")
            if "busy with another task" in err_msg.lower() or "code command was cancelled" in err_msg.lower():
                raise PlasticityBusyError(err_msg)
            if "revision" in err_msg.lower() and ("mismatch" in err_msg.lower() or "expected" in err_msg.lower()):
                raise PlasticityRevisionMismatchError(err_msg)
            raise PlasticityMCPError(err_msg)

        return payload

    def status(self) -> Dict[str, Any]:
        return self.call_tool("status", {})

    def execute_readonly(
        self,
        code: str,
        *,
        description: str = "Viewer read-only inspection",
        max_wait_s: float = 10.0,
    ) -> Dict[str, Any]:
        """Run synchronous JS inside Plasticity with `preview: true` strictly enforced."""
        deadline = time.monotonic() + max(0.2, float(max_wait_s))
        delay = 0.15

        with self._exec_lock:
            while True:
                st = self.status()
                if st.get("activeCommand") is not None and time.monotonic() < deadline:
                    time.sleep(min(delay, max(0.05, deadline - time.monotonic())))
                    delay = min(1.0, delay * 1.6)
                    continue
                try:
                    return self.call_tool(
                        "execute",
                        {
                            "code": code,
                            "description": description,
                            "preview": True,
                        },
                    )
                except PlasticityBusyError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(min(delay, max(0.05, deadline - time.monotonic())))
                    delay = min(1.0, delay * 1.6)

    def execute_checked_with_lock(
        self,
        code: str,
        *,
        expected_revision: str,
        description: str,
        preview: bool = False,
    ) -> Dict[str, Any]:
        """Execute an opt-in script guarded by `expectedRevision` optimistic locking."""
        rev = (expected_revision or "").strip()
        if not rev:
            raise ValueError("expectedRevision is required for non-preview Plasticity execution")
        with self._exec_lock:
            current = self.status()
            cur_rev = str(current.get("revision") or "")
            if cur_rev and cur_rev != rev:
                raise PlasticityRevisionMismatchError(
                    f"Revision mismatch: expected {rev}, current Plasticity revision is {cur_rev}"
                )
            return self.call_tool(
                "execute",
                {
                    "code": code,
                    "description": description,
                    "expectedRevision": rev,
                    "preview": bool(preview),
                },
            )


# ============================================================================
# 4. CodeMode JS Extraction Scripts & High-Level Scene Adapter
# ============================================================================

_JS_EXTRACT_HELPER = r"""
function __extractBodiesForViewer(bodyEntries) {
  if (!bodyEntries || bodyEntries.length === 0) return [];
  const bodyIds = bodyEntries.map(e => e.bodyId);
  const boxesRes = ev.boxes(bodyIds);
  const faultsRes = ev.faults(bodyIds);

  return bodyEntries.map((entry, bi) => {
    const bid = entry.bodyId;
    const ff = render.facetFaces(bid);
    const fIds = Array.from(ff.faces.ids);
    const eIds = Array.from(ff.edges.ids);

    const fGeom = fIds.length > 0 ? Array.from(ev.geometryClasses(fIds).classes) : [];
    const eGeom = eIds.length > 0 ? Array.from(ev.geometryClasses(eIds).classes) : [];
    const eConv = eIds.length > 0 ? Array.from(ev.edgesConvexities(eIds).convexities) : [];
    const eFacesRes = eIds.length > 0 ? find.faces(eIds) : { faces: [], offsets: [0] };

    const faultStates = [];
    if (faultsRes && faultsRes.offsets && bi + 1 < faultsRes.offsets.length) {
      const f0 = faultsRes.offsets[bi];
      const f1 = faultsRes.offsets[bi + 1];
      for (let k = f0; k < f1; ++k) {
        const code = faultsRes.states[k];
        faultStates.push(enums.FaultState[code] || String(code));
      }
    }

    const bbox = (boxesRes && boxesRes.bboxes && boxesRes.bboxes.length >= (bi + 1) * 6)
      ? Array.from(boxesRes.bboxes.slice(bi * 6, (bi + 1) * 6))
      : null;

    return {
      bodyId: bid,
      bodyKind: entry.bodyKind,
      name: entry.name,
      groupPath: entry.groupPath || [],
      material: entry.material || null,
      hidden: !!entry.hidden,
      invisible: !!entry.invisible,
      selfVisible: entry.selfVisible !== false,
      effectiveVisible: entry.effectiveVisible !== false,
      bbox,
      faultStates,
      positions: Array.from(ff.faces.positions),
      normals: Array.from(ff.faces.normals),
      indices: Array.from(ff.faces.indices),
      faceIds: fIds,
      faceStableIds: Array.from(ff.faces.stableIds),
      faceGroups: Array.from(ff.faces.groups),
      faceBboxes: Array.from(ff.faces.bboxes),
      faceGeomClasses: fGeom,
      edgeIds: eIds,
      edgeStableIds: Array.from(ff.edges.stableIds),
      edgeGroups: Array.from(ff.edges.groups),
      edgePositions: Array.from(ff.edges.positions),
      edgeConvexities: eConv,
      edgeGeomClasses: eGeom,
      edgeFaces: Array.from(eFacesRes.faces),
      edgeFaceOffsets: Array.from(eFacesRes.offsets),
    };
  });
}
"""


def _build_open_scene_js(
    probe_plasticity_path: str,
    include_facets: bool,
    facet_body_ids: Optional[Sequence[int]] = None,
) -> str:
    facet_ids_json = "null" if facet_body_ids is None else json.dumps([int(x) for x in facet_body_ids])
    return (
        _JS_EXTRACT_HELPER
        + f"\nconst __PROBE_PATH = {json.dumps(probe_plasticity_path)};\n"
        + f"const __INCLUDE_FACETS = {'true' if include_facets else 'false'};\n"
        + f"const __FACET_BODY_IDS = {facet_ids_json};\n"
        + r"""
const solidSet = new Set(Array.from(scene.solids || []));
const sheetSet = new Set(Array.from(scene.sheets || []));
const groupSet = new Set(Array.from(scene.groups || []));
const allBodies = [...solidSet, ...sheetSet];

const boxesAll = allBodies.length > 0 ? ev.boxes(allBodies) : { bboxes: [] };
const facesAll = allBodies.length > 0 ? find.faces(allBodies) : { faces: [], offsets: [0] };
const edgesAll = allBodies.length > 0 ? find.edges(allBodies) : { edges: [], offsets: [0] };
const geomSigByBody = new Map();
for (let i = 0; i < allBodies.length; ++i) {
  const bid = allBodies[i];
  const bKind = solidSet.has(bid) ? "solid" : "sheet";
  const bb = (boxesAll && boxesAll.bboxes && boxesAll.bboxes.length >= (i + 1) * 6)
    ? Array.from(boxesAll.bboxes.slice(i * 6, (i + 1) * 6)).map(v => Number(v || 0).toFixed(6)).join(",")
    : "";
  let fHash = 2166136261 >>> 0;
  let fCnt = 0;
  if (facesAll && facesAll.offsets && i + 1 < facesAll.offsets.length) {
    const f0 = facesAll.offsets[i];
    const f1 = facesAll.offsets[i + 1];
    fCnt = f1 - f0;
    for (let k = f0; k < f1; ++k) {
      fHash = Math.imul(fHash ^ (facesAll.faces[k] >>> 0), 16777619) >>> 0;
    }
  }
  let eHash = 2166136261 >>> 0;
  let eCnt = 0;
  if (edgesAll && edgesAll.offsets && i + 1 < edgesAll.offsets.length) {
    const e0 = edgesAll.offsets[i];
    const e1 = edgesAll.offsets[i + 1];
    eCnt = e1 - e0;
    for (let k = e0; k < e1; ++k) {
      eHash = Math.imul(eHash ^ (edgesAll.edges[k] >>> 0), 16777619) >>> 0;
    }
  }
  geomSigByBody.set(bid, `${bid}:${bKind}:${fCnt}:${fHash}:${eCnt}:${eHash}:${bb}`);
}

const origBodyNames = new Map();
for (const bid of allBodies) {
  const nm = scene.name(bid) || "";
  origBodyNames.set(bid, nm);
  scene.rename(bid, `__B_${bid}__\x1f${nm}`);
}
const origGroupNames = new Map();
for (const gk of groupSet) {
  const nm = scene.name(gk) || "";
  origGroupNames.set(gk, nm);
  scene.rename(gk, `__G_${gk}__\x1f${nm}`);
}

const visByBody = new Map();
const visByGroup = new Map();
if (allBodies.length > 0 && __PROBE_PATH) {
  io.export(__PROBE_PATH, allBodies);
  const imp = io.import(__PROBE_PATH);
  for (const bi of (imp.bodyInfos || [])) {
    const raw = String(bi.name || "");
    const m = raw.match(/^__B_(\d+)__\x1f/);
    if (m) {
      visByBody.set(Number(m[1]), { hidden: !!bi.hidden, invisible: !!bi.invisible });
    }
  }
  for (const gi of (imp.groups || [])) {
    const raw = String(gi.name || "");
    const m = raw.match(/^__G_([^\x1f]+)__\x1f/);
    if (m) {
      visByGroup.set(m[1], { hidden: !!gi.hidden, invisible: !!gi.invisible });
    }
  }
}

const orderedEntries = [];
const seenBodies = new Set();

function walkScene(parentKey, inheritedVisible, groupStack) {
  const kids = parentKey === undefined ? scene.children() : scene.children(parentKey);
  const groupNodes = [];
  const solidNodes = [];
  const sheetNodes = [];
  const localSolidEntries = [];
  const localSheetEntries = [];

  for (const ref of Array.from(kids || [])) {
    if (typeof ref === "string" && groupSet.has(ref)) {
      const gName = origGroupNames.get(ref) || `Group ${ref}`;
      const vf = visByGroup.get(ref) || { hidden: false, invisible: false };
      const selfVis = !vf.hidden && !vf.invisible;
      const effVis = inheritedVisible && selfVis;
      const childNodes = walkScene(ref, effVis, [...groupStack, gName]);
      if (childNodes.length > 0) {
        groupNodes.push({
          id: `g_${ref}`,
          group_key: ref,
          kind: "group",
          name: gName,
          hidden: vf.hidden,
          invisible: vf.invisible,
          self_visible: selfVis,
          effective_visible: effVis,
          children: childNodes,
        });
      }
    } else if (typeof ref === "number" && (solidSet.has(ref) || sheetSet.has(ref))) {
      seenBodies.add(ref);
      const bKind = solidSet.has(ref) ? "solid" : "sheet";
      const nm = origBodyNames.get(ref) || (bKind === "solid" ? `Solid ${ref}` : `Sheet ${ref}`);
      const vf = visByBody.get(ref) || { hidden: false, invisible: false };
      const selfVis = !vf.hidden && !vf.invisible;
      const effVis = inheritedVisible && selfVis;
      const mat = scene.material(ref);

      const entryObj = {
        bodyId: ref,
        bodyKind: bKind,
        geomSig: geomSigByBody.get(ref) || `${ref}:${bKind}`,
        name: nm,
        groupPath: [...groupStack],
        hidden: vf.hidden,
        invisible: vf.invisible,
        selfVisible: selfVis,
        effectiveVisible: effVis,
        material: mat ? {
          name: mat.name,
          color: mat.color,
          opacity: mat.opacity,
          metalness: mat.metalness,
          roughness: mat.roughness,
        } : null,
      };
      const nodeObj = {
        id: `b${ref}`,
        part_id: `b${ref}`,
        body_id: ref,
        kind: bKind,
        name: nm,
        hidden: vf.hidden,
        invisible: vf.invisible,
        self_visible: selfVis,
        effective_visible: effVis,
      };
      if (bKind === "solid") {
        localSolidEntries.push(entryObj);
        solidNodes.push(nodeObj);
      } else {
        localSheetEntries.push(entryObj);
        sheetNodes.push(nodeObj);
      }
    }
  }
  for (const e of localSolidEntries) orderedEntries.push(e);
  for (const e of localSheetEntries) orderedEntries.push(e);
  return [...groupNodes, ...solidNodes, ...sheetNodes];
}

const sceneTree = walkScene(undefined, true, []);

// Safety fallback for any body not reached via scene.children()
for (const bid of allBodies) {
  if (seenBodies.has(bid)) continue;
  const bKind = solidSet.has(bid) ? "solid" : "sheet";
  const nm = origBodyNames.get(bid) || (bKind === "solid" ? `Solid ${bid}` : `Sheet ${bid}`);
  const vf = visByBody.get(bid) || { hidden: false, invisible: false };
  const selfVis = !vf.hidden && !vf.invisible;
  const mat = scene.material(bid);
  orderedEntries.push({
    bodyId: bid,
    bodyKind: bKind,
    geomSig: geomSigByBody.get(bid) || `${bid}:${bKind}`,
    name: nm,
    groupPath: [],
    hidden: vf.hidden,
    invisible: vf.invisible,
    selfVisible: selfVis,
    effectiveVisible: selfVis,
    material: mat ? { name: mat.name, color: mat.color, opacity: mat.opacity } : null,
  });
  sceneTree.push({
    id: `b${bid}`,
    part_id: `b${bid}`,
    body_id: bid,
    kind: bKind,
    name: nm,
    hidden: vf.hidden,
    invisible: vf.invisible,
    self_visible: selfVis,
    effective_visible: selfVis,
  });
}

let facetTargets = [];
if (__INCLUDE_FACETS) {
  if (Array.isArray(__FACET_BODY_IDS)) {
    const wanted = new Set(__FACET_BODY_IDS);
    facetTargets = orderedEntries.filter(e => wanted.has(e.bodyId));
  } else {
    facetTargets = orderedEntries;
  }
}

return {
  sceneTree,
  entries: orderedEntries,
  bodies: facetTargets.length > 0 ? __extractBodiesForViewer(facetTargets) : [],
};
"""
    )


def _safe_cache_token(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (raw or "").strip()).strip("._")
    return cleaned or "empty"


@functools.lru_cache(maxsize=8)
def _file_digest(path: Path, mtime_ns: int, size: int) -> str:
    # Browser uploads have no absolute path. Never match two documents by basename alone.
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()[:16]


class PlasticitySceneAdapter:
    """High-level caching adapter connecting the viewer HTTP layer to Plasticity MCP."""

    LIVE_PROJECT_ID = "live"

    def __init__(
        self,
        data_dir: Path,
        client: Optional[PlasticityMCPClient] = None,
    ) -> None:
        self.data_dir = data_dir.resolve()
        self.cache_dir = self.data_dir / "cache"
        self.geom_cache_dir = self.cache_dir / "_geom"
        self.imports_dir = self.data_dir / "imports"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.geom_cache_dir.mkdir(parents=True, exist_ok=True)
        self.imports_dir.mkdir(parents=True, exist_ok=True)
        self.client = client or PlasticityMCPClient()
        self._lock = threading.RLock()

    def get_status(self) -> Dict[str, Any]:
        return self.client.status()

    def _version_key_from_status(self, st: Dict[str, Any]) -> str:
        crev = str(st.get("contentRevision") or "").strip()
        if crev:
            return _safe_cache_token(crev)
        rev = str(st.get("revision") or "").strip()
        if rev:
            return hashlib.sha256(rev.encode("utf-8")).hexdigest()[:16]
        return "empty"

    def _cache_manifest_path(self, version_key: str) -> Path:
        return self.cache_dir / version_key / "manifest.json"

    def _cache_part_gz_path(self, version_key: str, part_id: str) -> Path:
        return self.cache_dir / version_key / f"{_safe_cache_token(part_id)}.v1.json.gz"

    def _geom_cache_paths(self, geom_hash: str) -> Tuple[Path, Path]:
        tok = _safe_cache_token(geom_hash)
        return (
            self.geom_cache_dir / f"{tok}.v1.json.gz",
            self.geom_cache_dir / f"{tok}.meta.json",
        )

    @staticmethod
    def _compute_geom_hash(entry: Dict[str, Any]) -> str:
        raw_sig = str(entry.get("geomSig") or f"{entry.get('bodyId')}:{entry.get('bodyKind')}")
        return hashlib.sha256(raw_sig.encode("utf-8")).hexdigest()[:24]

    @staticmethod
    def _compute_scene_geometry_fingerprint(parts_meta: Sequence[Dict[str, Any]]) -> str:
        tokens = [
            f"{p.get('part_id')}:{p.get('geom_hash') or p.get('triangle_count', 0)}"
            for p in parts_meta
        ]
        return hashlib.sha256("|".join(tokens).encode("utf-8")).hexdigest()[:24]

    def _run_open_scene_probe(
        self,
        *,
        include_facets: bool,
        facet_body_ids: Optional[Sequence[int]] = None,
    ) -> Dict[str, Any]:
        tmp_dir = Path(tempfile.mkdtemp(prefix="plasticity_viewer_tree_"))
        try:
            probe_file = tmp_dir / "scene_probe.plasticity"
            js_code = _build_open_scene_js(
                str(probe_file),
                include_facets=include_facets,
                facet_body_ids=facet_body_ids,
            )
            return self.client.execute_readonly(
                js_code,
                description="Read-only viewer hierarchy, visibility & tessellation probe",
            )
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def ensure_live_snapshot(self) -> Dict[str, Any]:
        """Fetch or reuse cached part catalog, scene tree & meshes for the open Plasticity document."""
        st = self.client.status()
        revision = str(st.get("revision") or "")
        content_revision = str(st.get("contentRevision") or "")
        version_key = self._version_key_from_status(st)
        manifest_path = self._cache_manifest_path(version_key)

        if manifest_path.is_file():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if manifest.get("revision") == revision and "scene_tree" in manifest:
                if "geometry_fingerprint" not in manifest:
                    manifest["geometry_fingerprint"] = self._compute_scene_geometry_fingerprint(
                        manifest.get("parts") or []
                    )
                manifest["is_dirty"] = bool(st.get("isDirty", False))
                manifest["file_path"] = st.get("filePath")
                return manifest

        with self._lock:
            vdir = self.cache_dir / version_key
            vdir.mkdir(parents=True, exist_ok=True)

            existing_manifest: Optional[Dict[str, Any]] = None
            if manifest_path.is_file():
                existing_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                if existing_manifest.get("revision") == revision and "scene_tree" in existing_manifest:
                    if "geometry_fingerprint" not in existing_manifest:
                        existing_manifest["geometry_fingerprint"] = self._compute_scene_geometry_fingerprint(
                            existing_manifest.get("parts") or []
                        )
                    return existing_manifest

            # Probe hierarchy, visibility, and lightweight per-body geometry signatures first
            try:
                reply = self._run_open_scene_probe(include_facets=False)
            except PlasticityBusyError:
                if existing_manifest and "scene_tree" in existing_manifest:
                    return existing_manifest
                latest_cached = sorted(
                    self.cache_dir.glob("*/manifest.json"),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
                for cand in latest_cached:
                    data = json.loads(cand.read_text(encoding="utf-8"))
                    if "scene_tree" in data:
                        return data
                raise

            exec_rev = str(reply.get("revision") or revision)
            val = reply.get("value") or {}
            scene_tree = val.get("sceneTree") or []
            entries = val.get("entries") or []

            # Determine which bodies (if any) are not yet in the cross-revision geometry cache
            missing_body_ids: List[int] = []
            entry_geom_hashes: Dict[int, str] = {}
            for entry in entries:
                bid = int(entry["bodyId"])
                gh = self._compute_geom_hash(entry)
                entry_geom_hashes[bid] = gh
                g_gz, g_meta = self._geom_cache_paths(gh)
                if not (g_gz.is_file() and g_meta.is_file()):
                    missing_body_ids.append(bid)

            faceted_by_id: Dict[int, Dict[str, Any]] = {}
            if missing_body_ids:
                facet_reply = self._run_open_scene_probe(
                    include_facets=True,
                    facet_body_ids=missing_body_ids,
                )
                exec_rev = str(facet_reply.get("revision") or exec_rev)
                fval = facet_reply.get("value") or {}
                if fval.get("sceneTree") is not None:
                    scene_tree = fval.get("sceneTree") or scene_tree
                if fval.get("entries") is not None:
                    entries = fval.get("entries") or entries
                for raw_b in fval.get("bodies") or []:
                    faceted_by_id[int(raw_b["bodyId"])] = raw_b

            parts_meta: List[Dict[str, Any]] = []
            for entry in entries:
                bid = int(entry["bodyId"])
                part_id = f"b{bid}"
                gh = entry_geom_hashes.get(bid) or self._compute_geom_hash(entry)
                raw_name = str(entry.get("name") or f"Body {bid}").strip() or f"Body {bid}"
                mat = entry.get("material") if isinstance(entry.get("material"), dict) else None
                opacity = 1.0
                if mat and isinstance(mat.get("opacity"), (int, float)):
                    opacity = max(0.05, min(1.0, float(mat["opacity"])))

                g_gz, g_meta = self._geom_cache_paths(gh)
                dst_gz = self._cache_part_gz_path(version_key, part_id)

                if bid in faceted_by_id:
                    mesh_dict = convert_raw_body_facet_to_viewer_mesh(
                        faceted_by_id[bid],
                        revision=exec_rev,
                        content_revision=content_revision,
                    )
                    canonical = json.dumps(
                        mesh_dict, ensure_ascii=False, separators=(",", ":")
                    ).encode("utf-8")
                    gz_bytes = gzip.compress(canonical, compresslevel=6)

                    tmp_gz = vdir / f".tmp.{os.getpid()}.{threading.get_ident()}.{part_id}.gz"
                    tmp_gz.write_bytes(gz_bytes)
                    tmp_gz.replace(dst_gz)

                    static_stats = {
                        "fault_count": mesh_dict["fault_count"],
                        "fault_states": mesh_dict["fault_states"],
                        "oracle_passed": mesh_dict["oracle_passed"],
                        "bbox_min": mesh_dict["bbox_min"],
                        "bbox_max": mesh_dict["bbox_max"],
                        "face_count": mesh_dict["F"],
                        "edge_count": mesh_dict["E"],
                        "triangle_count": len(mesh_dict["indices"]) // 3,
                    }
                    tmp_ggz = self.geom_cache_dir / f".tmp.{os.getpid()}.{threading.get_ident()}.{gh}.gz"
                    tmp_ggz.write_bytes(gz_bytes)
                    tmp_ggz.replace(g_gz)
                    tmp_gm = self.geom_cache_dir / f".tmp.{os.getpid()}.{threading.get_ident()}.{gh}.meta.json"
                    tmp_gm.write_text(json.dumps(static_stats, ensure_ascii=False), encoding="utf-8")
                    tmp_gm.replace(g_meta)
                elif g_gz.is_file() and g_meta.is_file():
                    static_stats = json.loads(g_meta.read_text(encoding="utf-8"))
                    if not dst_gz.is_file():
                        # Rewrite revision/content_revision header lightly ONLY if needed?
                        # Actually get_part_mesh_gz serves dst_gz directly; updating revision/content_revision
                        # inside cached JSON keeps mesh.content_revision aligned with current manifest.
                        mesh_dict = json.loads(gzip.decompress(g_gz.read_bytes()).decode("utf-8"))
                        mesh_dict["revision"] = exec_rev
                        mesh_dict["content_revision"] = content_revision
                        gz_bytes = gzip.compress(
                            json.dumps(mesh_dict, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                            compresslevel=6,
                        )
                        tmp_gz = vdir / f".tmp.{os.getpid()}.{threading.get_ident()}.{part_id}.gz"
                        tmp_gz.write_bytes(gz_bytes)
                        tmp_gz.replace(dst_gz)
                else:
                    # Fallback single-body facet fetch if geometry changed mid-probe
                    single_reply = self._run_open_scene_probe(
                        include_facets=True,
                        facet_body_ids=[bid],
                    )
                    sbodies = (single_reply.get("value") or {}).get("bodies") or []
                    if not sbodies:
                        continue
                    mesh_dict = convert_raw_body_facet_to_viewer_mesh(
                        sbodies[0],
                        revision=exec_rev,
                        content_revision=content_revision,
                    )
                    gz_bytes = gzip.compress(
                        json.dumps(mesh_dict, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                        compresslevel=6,
                    )
                    dst_gz.write_bytes(gz_bytes)
                    static_stats = {
                        "fault_count": mesh_dict["fault_count"],
                        "fault_states": mesh_dict["fault_states"],
                        "oracle_passed": mesh_dict["oracle_passed"],
                        "bbox_min": mesh_dict["bbox_min"],
                        "bbox_max": mesh_dict["bbox_max"],
                        "face_count": mesh_dict["F"],
                        "edge_count": mesh_dict["E"],
                        "triangle_count": len(mesh_dict["indices"]) // 3,
                    }

                parts_meta.append(
                    {
                        "part_id": part_id,
                        "label": raw_name,
                        "body_id": bid,
                        "body_kind": str(entry.get("bodyKind") or "solid"),
                        "geom_hash": gh,
                        "group_path": entry.get("groupPath") or [],
                        "visible": bool(entry.get("effectiveVisible", True)),
                        "self_visible": bool(entry.get("selfVisible", True)),
                        "hidden": bool(entry.get("hidden", False)),
                        "invisible": bool(entry.get("invisible", False)),
                        "opacity": opacity,
                        "plasticity_material": mat,
                        **static_stats,
                    }
                )

            doc_title = (
                Path(st["filePath"]).name
                if st.get("filePath")
                else f"Untitled ({str(st.get('documentId') or 'live')[:8]})"
            )
            geom_fp = self._compute_scene_geometry_fingerprint(parts_meta)
            manifest = {
                "project_id": self.LIVE_PROJECT_ID,
                "title": doc_title,
                "version": version_key,
                "document_id": st.get("documentId"),
                "file_path": st.get("filePath"),
                "is_dirty": bool(st.get("isDirty", False)),
                "revision": exec_rev,
                "content_revision": content_revision,
                "geometry_fingerprint": geom_fp,
                "plasticity_display_units": st.get("units") or {},
                "units": {"length": "mm", "angle": "deg"},
                "scene_tree": scene_tree,
                "parts": parts_meta,
            }
            tmp_mf = vdir / f".tmp.{os.getpid()}.{threading.get_ident()}.manifest.json"
            tmp_mf.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp_mf.replace(manifest_path)
            return manifest

    def _source_changed(self, upload_id: str, source_path: str) -> bool:
        # Only check paths already opened through the bridge, never a path supplied by a poll.
        if not source_path or not re.fullmatch(r"import:[0-9a-f]{16}", upload_id):
            return False
        digest = upload_id.split(":")[1]
        manifest = self.imports_dir / f"drop-{digest[:10]}" / "v1" / "manifest.json"
        try:
            cached = json.loads(manifest.read_text(encoding="utf-8"))
            if cached.get("source_path") != source_path or cached.get("document_id") != upload_id:
                return False
            source = Path(source_path)
            stat = source.stat()
            return source.is_file() and _file_digest(source, stat.st_mtime_ns, stat.st_size) != digest
        except (OSError, ValueError):
            return False

    def poll_live_sync(
        self,
        *,
        known_revision: str = "",
        known_geom_fp: str = "",
        document_id: str = "",
        source_path: str = "",
        upload_id: str = "",
    ) -> Dict[str, Any]:
        """Fast (~1.3ms idle) live state check; extracts updated visibility/tree or meshes only when changed."""
        try:
            st = self.client.status()
        except PlasticityUnavailableError:
            if not upload_id.startswith("import:"):
                raise
            # Continue watching the source file while Plasticity is offline.
            st = {}
        cur_rev = str(st.get("revision") or "")
        cur_crev = str(st.get("contentRevision") or "")

        if document_id or source_path or upload_id:
            path = st.get("filePath")
            matches = bool(document_id and document_id == st.get("documentId"))
            if path and source_path:
                matches = matches or Path(path).resolve() == Path(source_path).resolve()
            elif path and upload_id.startswith("import:") and not matches:
                try:
                    source = Path(path)
                    stat = source.stat()
                    matches = upload_id == "import:" + _file_digest(source, stat.st_mtime_ns, stat.st_size)
                except OSError:
                    pass
            if not matches:
                return {
                    "ok": True, "changed": False, "connected": False,
                    "source_changed": self._source_changed(upload_id, source_path),
                }

        if st.get("activeCommand") is not None:
            return {
                "ok": True,
                "changed": False,
                "busy": True,
                "revision": cur_rev,
                "content_revision": cur_crev,
            }

        if known_revision and cur_rev == known_revision:
            return {
                "ok": True,
                "changed": False,
                "busy": False,
                "revision": cur_rev,
                "content_revision": cur_crev,
            }

        live = self.ensure_live_snapshot()
        if live.get("document_id") != st.get("documentId"):
            return {"ok": True, "changed": False, "connected": False}
        new_geom_fp = str(
            live.get("geometry_fingerprint")
            or self._compute_scene_geometry_fingerprint(live.get("parts") or [])
        )
        geometry_changed = (not known_geom_fp) or (new_geom_fp != known_geom_fp)
        return {
            "ok": True,
            "changed": True,
            "busy": False,
            "geometry_changed": geometry_changed,
            "document_id": live.get("document_id"),
            "version": live["version"],
            "title": live.get("title", "Plasticity Live"),
            "file_path": live.get("file_path"),
            "is_dirty": bool(live.get("is_dirty", False)),
            "revision": live.get("revision", cur_rev),
            "content_revision": live.get("content_revision", cur_crev),
            "geometry_fingerprint": new_geom_fp,
            "scene_tree": live.get("scene_tree") or [],
            "parts": live.get("parts") or [],
        }

    def set_plasticity_visibility(
        self,
        *,
        hide_refs: Sequence[Any] = (),
        unhide_refs: Sequence[Any] = (),
        expected_revision: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Sync viewer visibility toggles (`scene.hide` / `scene.unhide`) directly to Plasticity."""
        def _clean_refs(raw_list: Sequence[Any]) -> List[Any]:
            out: List[Any] = []
            for item in raw_list or ():
                if isinstance(item, bool) or item is None:
                    continue
                if isinstance(item, int):
                    if item > 0:
                        out.append(int(item))
                elif isinstance(item, str):
                    s = item.strip()
                    if s:
                        out.append(s)
            return out

        clean_hide = _clean_refs(hide_refs)
        clean_unhide = _clean_refs(unhide_refs)
        if not clean_hide and not clean_unhide:
            st = self.client.status()
            return {
                "ok": True,
                "changed": False,
                "revision": st.get("revision"),
                "content_revision": st.get("contentRevision"),
            }

        code = (
            f"const hideRefs = {json.dumps(clean_hide)};\n"
            f"const unhideRefs = {json.dumps(clean_unhide)};\n"
            f"if (hideRefs.length > 0) scene.hide(hideRefs);\n"
            f"if (unhideRefs.length > 0) scene.unhide(unhideRefs);\n"
            f"return {{ hiddenCount: hideRefs.length, unhiddenCount: unhideRefs.length }};\n"
        )

        with self.client._exec_lock:
            st_now = self.client.status()
            if st_now.get("activeCommand") is not None:
                raise PlasticityBusyError("Plasticity is currently running an active command")
            lock_rev = str(expected_revision or "").strip()
            reply = self.client.execute_checked_with_lock(
                code,
                expected_revision=lock_rev,
                description="Sync viewer outliner visibility to Plasticity",
                preview=False,
            )
            st_after = self.client.status()

        return {
            "ok": True,
            "changed": True,
            "revision": str(reply.get("revision") or st_after.get("revision") or ""),
            "content_revision": str(st_after.get("contentRevision") or ""),
            "result": reply.get("value"),
        }

    def import_external_cad_bytes(
        self,
        filename: str,
        payload: bytes,
        *,
        display_title: Optional[str] = None,
        source_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Preview-import a dropped CAD file (`.step`, `.plasticity`, `.x_t`, etc.) with hierarchy intact."""
        if not payload:
            raise ValueError("Uploaded CAD file is empty")
        basename = Path(filename or "upload.step")
        ext = basename.suffix.lower()
        if ext in {".step", ".stp", ".plasticity", ".x_t", ".x_b", ".iges", ".igs", ".sat"}:
            stem, suffix = basename.stem, basename.suffix
        else:
            stem, suffix = basename.name, ".step"
        safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._") or "upload"
        safe_name = safe_stem + suffix

        now_ts = time.time()
        effective_title = (display_title or "").strip() or Path(filename).name or safe_name
        digest = hashlib.sha256(payload).hexdigest()[:16]
        project_id = f"drop-{digest[:10]}"
        version_key = "v1"
        pdir = self.imports_dir / project_id / version_key
        manifest_path = pdir / "manifest.json"
        if manifest_path.is_file():
            cached = json.loads(manifest_path.read_text(encoding="utf-8"))
            cached["opened_at"] = now_ts
            if display_title:
                cached["title"] = effective_title
            if source_path:
                cached["source_path"] = source_path
            manifest_path.write_text(json.dumps(cached, ensure_ascii=False, indent=2), encoding="utf-8")
            return cached

        with tempfile.TemporaryDirectory(prefix="plasticity_viewer_import_") as tdir:
            tmp_cad = Path(tdir) / safe_name
            tmp_cad.write_bytes(payload)
            js_code = (
                _JS_EXTRACT_HELPER
                + f"\nconst imp = io.import({json.dumps(str(tmp_cad))});\n"
                + r"""
const ids = Array.from(imp.report.results || []);
const bTypes = ids.length > 0 ? Array.from(ev.types(ids).types) : [];
let groups = [];
let bodyParents = [];
let bodyHidden = [];
let bodyInvisible = [];
let names = [];

if (Array.isArray(imp.bodyInfos)) {
  groups = (imp.groups || []).map(g => ({
    name: g && g.name ? String(g.name) : "Group",
    parent: typeof (g && g.parent) === "number" ? g.parent : -1,
    hidden: !!(g && g.hidden),
    invisible: !!(g && g.invisible),
  }));
  names = imp.bodyInfos.map(b => b && b.name ? String(b.name) : "");
  bodyParents = imp.bodyInfos.map(b => typeof (b && b.parent) === "number" ? b.parent : -1);
  bodyHidden = imp.bodyInfos.map(b => !!(b && b.hidden));
  bodyInvisible = imp.bodyInfos.map(b => !!(b && b.invisible));
} else if (imp.metadata) {
  const mg = imp.metadata.groups || [];
  const g2p = imp.metadata.group2parent || [];
  groups = mg.map((gName, gi) => ({
    name: gName ? String(gName) : `Component ${gi + 1}`,
    parent: typeof g2p[gi] === "number" ? g2p[gi] : -1,
    hidden: false,
    invisible: false,
  }));
  names = (imp.metadata.names || []).map(n => n ? String(n) : "");
  bodyParents = (imp.metadata.body2parent || []).map(p => typeof p === "number" ? p : -1);
}

const solidVal = enums.BodyType.Solid;
const sheetVal = enums.BodyType.Sheet !== undefined ? enums.BodyType.Sheet : enums.BodyType.SheetBody;
const entries = ids
  .map((bid, idx) => ({ bid, idx, bt: bTypes[idx] }))
  .filter(item => item.bt === solidVal || item.bt === sheetVal)
  .map(({ bid, idx, bt }) => ({
    bodyId: bid,
    bodyKind: bt === solidVal ? "solid" : "sheet",
    name: (names[idx] && names[idx].trim()) || `Part ${idx + 1}`,
    parentGroupIndex: typeof bodyParents[idx] === "number" ? bodyParents[idx] : -1,
    hidden: !!bodyHidden[idx],
    invisible: !!bodyInvisible[idx],
    groupPath: [],
    material: null,
  }));

return {
  groups,
  entriesMeta: entries.map(e => ({
    bodyId: e.bodyId,
    bodyKind: e.bodyKind,
    name: e.name,
    parentGroupIndex: e.parentGroupIndex,
    hidden: e.hidden,
    invisible: e.invisible,
  })),
  bodies: __extractBodiesForViewer(entries),
};
"""
            )
            cegitsu_mesh = None
            try:
                reply = self.client.execute_readonly(
                    js_code,
                    description=f"Preview-only import of {safe_name} for viewer",
                )
                revision = str(self.client.status().get("revision") or "")
                val = reply.get("value") or {}
            except PlasticityUnavailableError:
                if ext not in {".step", ".stp"}:
                    raise
                cegitsu_mesh = _cegitsu_step_mesh(tmp_cad)
                revision = f"cegitsu:{digest}"
                val = {"bodies": [{"bodyId": 1, "name": effective_title}]}

        content_revision = f"import:{digest}"
        raw_bodies = val.get("bodies") or []
        entries_meta = val.get("entriesMeta") or []
        imp_groups = val.get("groups") or []
        if not raw_bodies:
            raise ValueError(f"No solid or sheet bodies found in {safe_name}")

        pdir.mkdir(parents=True, exist_ok=True)
        tree_part_inputs: List[Dict[str, Any]] = []
        parts_meta: List[Dict[str, Any]] = []

        for idx, entry in enumerate(raw_bodies):
            part_id = f"p{idx + 1}"
            raw_name = str(entry.get("name") or f"Part {idx + 1}").strip()
            em = entries_meta[idx] if idx < len(entries_meta) else {}
            mesh_dict = cegitsu_mesh or convert_raw_body_facet_to_viewer_mesh(
                entry,
                revision=revision,
                content_revision=content_revision,
            )
            gz_bytes = gzip.compress(
                json.dumps(mesh_dict, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                compresslevel=6,
            )
            (pdir / f"{part_id}.v1.json.gz").write_bytes(gz_bytes)

            hidden = bool(em.get("hidden", False))
            invisible = bool(em.get("invisible", False))
            body_kind = str(em.get("bodyKind") or "solid")
            tree_part_inputs.append(
                {
                    "part_id": part_id,
                    "body_id": int(entry["bodyId"]),
                    "body_kind": body_kind,
                    "label": raw_name,
                    "parent_group_index": int(em.get("parentGroupIndex", -1)),
                    "hidden": hidden,
                    "invisible": invisible,
                }
            )
            parts_meta.append(
                {
                    "part_id": part_id,
                    "label": raw_name,
                    "body_id": int(entry["bodyId"]),
                    "body_kind": body_kind,
                    "visible": not hidden and not invisible,
                    "self_visible": not hidden and not invisible,
                    "hidden": hidden,
                    "invisible": invisible,
                    "opacity": 1.0,
                    "fault_count": mesh_dict.get("fault_count"),
                    "fault_states": mesh_dict.get("fault_states", []),
                    "oracle_passed": mesh_dict.get("oracle_passed"),
                    "bbox_min": mesh_dict["bbox_min"],
                    "bbox_max": mesh_dict["bbox_max"],
                }
            )

        scene_tree = build_imported_scene_tree(tree_part_inputs, imp_groups)
        eff_vis_by_part: Dict[str, bool] = {}

        def _collect_vis(nodes: Sequence[Dict[str, Any]]) -> None:
            for n in nodes:
                if n.get("kind") == "group":
                    _collect_vis(n.get("children") or [])
                elif n.get("part_id"):
                    eff_vis_by_part[str(n["part_id"])] = bool(n.get("effective_visible", True))

        _collect_vis(scene_tree)
        for pm in parts_meta:
            if pm["part_id"] in eff_vis_by_part:
                pm["visible"] = eff_vis_by_part[pm["part_id"]]

        manifest = {
            "project_id": project_id,
            "title": effective_title,
            "version": version_key,
            "document_id": f"import:{digest}",
            "backend": "cegitsu" if cegitsu_mesh is not None else "plasticity",
            "file_path": source_path or filename,
            "source_path": source_path,
            "opened_at": now_ts,
            "is_dirty": False,
            "revision": revision,
            "content_revision": content_revision,
            "units": {"length": "mm", "angle": "deg"},
            "scene_tree": scene_tree,
            "parts": parts_meta,
        }
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return manifest

    @staticmethod
    def format_cad_path_title(p: Path) -> str:
        generic_stems = {"all_5bodies", "target_5bodies", "input_outer", "input_hardware", "hardware"}
        if p.stem.lower() in generic_stems and p.parent.name:
            parent_name = p.parent.name
            grand = p.parent.parent.name if p.parent.parent else ""
            if grand and grand not in {"out", "out_standalone", "msl_dataset", "plasticity", "Documents"}:
                return f"{grand} · {parent_name}"
            return parent_name
        return p.name

    def import_external_cad_path(self, raw_path: str | Path) -> Dict[str, Any]:
        """Preview-import a local CAD file on disk by path without browser upload overhead."""
        p = Path(raw_path).expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"CAD file not found: {p}")
        if p.suffix.lower() not in {".step", ".stp", ".plasticity", ".x_t", ".x_b", ".iges", ".igs", ".sat"}:
            raise ValueError(f"Unsupported CAD file extension: {p.suffix}")
        title = self.format_cad_path_title(p)
        return self.import_external_cad_bytes(
            p.name,
            p.read_bytes(),
            display_title=title,
            source_path=str(p),
        )

    def preview_export_bytes(self, body_ids: Sequence[int], suffix: str = ".step") -> bytes:
        """Export bodies in `preview: true` mode and guarantee temporary file cleanup on disk."""
        ids = [int(b) for b in body_ids]
        if not ids:
            raise ValueError("body_ids must not be empty")
        ext = suffix if suffix.startswith(".") else f".{suffix}"
        tmp_dir = Path(tempfile.mkdtemp(prefix="plasticity_preview_export_"))
        try:
            out_file = tmp_dir / f"export_{os.getpid()}_{int(time.time() * 1000)}{ext}"
            code = f"io.export({json.dumps(str(out_file))}, {json.dumps(ids)}); return {{ exported: true }};"
            self.client.execute_readonly(code, description="Temporary preview export with cleanup")
            if not out_file.is_file():
                raise PlasticityMCPError(f"Preview export did not produce {out_file.name}")
            return out_file.read_bytes()
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def _discover_recent_workspace_files(self, known_paths: Sequence[str], limit: int = 6) -> List[Dict[str, Any]]:
        workspace_root = self.data_dir.parent.parent
        known_set = {str(Path(kp).resolve()) for kp in known_paths if kp}
        candidates: List[Tuple[float, Path]] = []
        search_patterns = [
            workspace_root / "msl-plasticity" / "out_standalone",
            workspace_root / "msl-plasticity" / "out",
            workspace_root / "projects",
            workspace_root,
        ]
        seen: set[Path] = set()
        for base in search_patterns:
            if not base.is_dir():
                continue
            if base == workspace_root:
                it = list(base.glob("*.plasticity")) + list(base.glob("*.step")) + list(base.glob("*.stp"))
            elif base.name in {"out_standalone", "out"}:
                it = list(base.glob("*/*/all_5bodies.step")) + list(base.glob("*/all_5bodies.step"))
            else:
                it = list(base.glob("*/*.plasticity")) + list(base.glob("*/exports/*.step"))
            for f in it:
                try:
                    rp = f.resolve()
                    if rp in seen or str(rp) in known_set or not rp.is_file():
                        continue
                    seen.add(rp)
                    candidates.append((rp.stat().st_mtime, rp))
                except OSError:
                    continue
        candidates.sort(key=lambda item: item[0], reverse=True)
        out: List[Dict[str, Any]] = []
        for mtime, rp in candidates[:limit]:
            out.append(
                {
                    "path": str(rp),
                    "title": self.format_cad_path_title(rp),
                    "ext": rp.suffix.lower().lstrip("."),
                    "updated_at": mtime,
                }
            )
        return out

    def list_projects(self, *, fast: bool = False) -> Dict[str, Any]:
        projects: List[Dict[str, Any]] = []
        live_available = False
        live_error: Optional[str] = None

        if fast:
            # The start page only needs the actual open document, never a cached live placeholder.
            try:
                st = self.client.status()
                path = st.get("filePath")
                doc_id = st.get("documentId")
                if doc_id:
                    live_available = True
                    projects.append({
                        "project_id": self.LIVE_PROJECT_ID,
                        "title": Path(path).name if path else f"Untitled ({doc_id[:8]})",
                        "file_path": path,
                        "document_id": doc_id,
                        "latest_version": "latest",
                        "is_live": True,
                    })
            except PlasticityMCPError as exc:
                live_error = str(exc)
        else:
            try:
                live = self.ensure_live_snapshot()
                live_available = True
                projects.append(
                    {
                        "project_id": self.LIVE_PROJECT_ID,
                        "title": live.get("title", "Plasticity Live"),
                        "latest_version": live["version"],
                        "versions": [live["version"]],
                        "revision": live.get("revision"),
                        "content_revision": live.get("content_revision"),
                        "part_count": len(live.get("parts") or []),
                        "file_path": live.get("file_path"),
                        "is_live": True,
                    }
                )
            except PlasticityBusyError:
                raise
            except Exception as exc:
                live_error = str(exc)

        imported_entries: List[Tuple[float, Dict[str, Any]]] = []
        known_paths: List[str] = []
        if self.imports_dir.is_dir():
            for entry in self.imports_dir.iterdir():
                mf = entry / "v1" / "manifest.json"
                if mf.is_file():
                    try:
                        data = json.loads(mf.read_text(encoding="utf-8"))
                        ts = float(data.get("opened_at") or mf.stat().st_mtime)
                        sp = data.get("source_path")
                        if isinstance(sp, str) and sp:
                            known_paths.append(sp)
                        imported_entries.append(
                            (
                                ts,
                                {
                                    "project_id": data["project_id"],
                                    "title": data.get("title", data["project_id"]),
                                    "latest_version": "v1",
                                    "versions": ["v1"],
                                    "revision": data.get("revision"),
                                    "content_revision": data.get("content_revision"),
                                    "part_count": len(data.get("parts") or []),
                                    "opened_at": ts,
                                    "source_path": sp,
                                    "is_live": False,
                                },
                            )
                        )
                    except Exception:
                        continue
        imported_entries.sort(key=lambda item: item[0], reverse=True)
        seen_sources = set()
        for _, entry in imported_entries:
            source = entry["source_path"]
            if source and source in seen_sources:
                continue
            if source:
                seen_sources.add(source)
            projects.append(entry)

        return {
            "projects": projects,
            "legacy_models": [],
            "live_available": live_available,
            "live_error": live_error,
            "suggested_files": self._discover_recent_workspace_files(known_paths, limit=6),
        }

    def get_version_detail(self, project_id: str, version: str = "latest") -> Dict[str, Any]:
        pid = (project_id or self.LIVE_PROJECT_ID).strip()
        ver = (version or "latest").strip()
        if pid == self.LIVE_PROJECT_ID:
            if ver == "latest":
                return self.ensure_live_snapshot()
            cached_mf = self._cache_manifest_path(_safe_cache_token(ver))
            if cached_mf.is_file():
                return json.loads(cached_mf.read_text(encoding="utf-8"))
            raise FileNotFoundError(f"Unknown Plasticity live version: {ver}")

        mf = self.imports_dir / _safe_cache_token(pid) / "v1" / "manifest.json"
        if mf.is_file():
            return json.loads(mf.read_text(encoding="utf-8"))
        raise FileNotFoundError(f"Unknown project_id: {pid}")

    def get_part_mesh_gz(self, project_id: str, version: str, part_id: Optional[str]) -> bytes:
        detail = self.get_version_detail(project_id, version)
        resolved_ver = detail["version"]
        parts = detail.get("parts") or []
        if not parts:
            raise FileNotFoundError("Current Plasticity document has no solids or sheets")

        chosen_part = (part_id or "").strip() or str(parts[0]["part_id"])
        if detail["project_id"] == self.LIVE_PROJECT_ID:
            gz_path = self._cache_part_gz_path(resolved_ver, chosen_part)
        else:
            gz_path = (
                self.imports_dir
                / _safe_cache_token(detail["project_id"])
                / "v1"
                / f"{_safe_cache_token(chosen_part)}.v1.json.gz"
            )
        if not gz_path.is_file():
            raise FileNotFoundError(f"Mesh cache not found for part '{chosen_part}'")
        return gz_path.read_bytes()

    def sync_plasticity_viewport(
        self,
        view: str,
        *,
        expected_revision: str,
        fit: str = "all",
    ) -> Dict[str, Any]:
        """Opt-in preset camera sync to Plasticity's active viewport with `expectedRevision` lock."""
        allowed_views = {"iso", "top", "front", "right", "back", "bottom", "left"}
        v = (view or "").strip().lower()
        if v not in allowed_views:
            raise ValueError(f"Unsupported Plasticity preset view: {view}")
        f = "selection" if fit == "selection" else "all"
        code = (
            f"const faults = scene.solids.length ? ev.faults(scene.solids) : {{ states: [] }};\n"
            f"viewport({{ view: {json.dumps(v)}, fit: {json.dumps(f)} }});\n"
            f"return {{ syncedView: {json.dumps(v)}, faultCount: faults.states ? faults.states.length : 0 }};"
        )
        reply = self.client.execute_checked_with_lock(
            code,
            expected_revision=expected_revision,
            description=f"Sync Plasticity viewport to {v}",
            preview=False,
        )
        return {
            "ok": True,
            "revision": reply.get("revision"),
            "result": reply.get("value"),
        }
