#!/usr/bin/env python3
"""Revision-stamped multi-shot snapshot & spatial pin persistence + T3 agent sender.

Guarantees:
1. Every captured shot (`raw.png`, `annotated.png`, `meta.json`) stamps Plasticity's
   `revision`, `contentRevision`, `documentId`, `filePath`, `selected_parts` (multi-select),
   and `mm`/`deg` camera pose (plus `plasticity_capture_camera_m`).
2. Multiple queued overlay shots from the viewer are bundled into one structured wakeup
   message and delivered to the active T3 Code thread via T3 ACP MCP (`t3_thread_list` /
   `t3_thread_send`) or legacy `t3` CLI / optional webhook.
3. Face/edge spatial comment pins remain strictly scoped by `contentRevision` so silent
   `faceStableIds` renumbering after Booleans cannot mis-associate old IDs.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import threading
import urllib.request
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from plasticity_adapter import camera_mm_to_plasticity_capture

DEFAULT_T3_DESKTOP_NODE = "/Applications/T3 Code (Nightly).app/Contents/MacOS/T3 Code (Nightly)"
DEFAULT_T3_DESKTOP_ENTRY = (
    "/Applications/T3 Code (Nightly).app/Contents/Resources/app.asar/apps/server/dist/bin.mjs"
)


def _decode_png_input(raw_value: str) -> bytes:
    s = (raw_value or "").strip()
    if not s:
        raise ValueError("Empty PNG payload")
    if s.startswith("data:"):
        comma = s.find(",")
        if comma < 0:
            raise ValueError("Malformed data URL for PNG")
        s = s[comma + 1 :]
    data = base64.b64decode(s, validate=False)
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Decoded bytes do not have a valid PNG signature")
    return data


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _entry_path_exists(entry: str) -> bool:
    """Return True for regular files as well as scripts inside Electron `.asar` bundles."""
    if not entry:
        return False
    p = Path(entry)
    if p.is_file():
        return True
    lower = entry.lower()
    asar_idx = lower.find(".asar/")
    if asar_idx >= 0:
        return Path(entry[: asar_idx + 5]).is_file()
    return False


def resolve_t3_acp_runner() -> Optional[Tuple[str, str]]:
    """Locate `(node_bin, entrypoint_mjs)` for `acp-mcp-call` if available on macOS/Linux."""
    node_bin = os.environ.get("T3_ACP_MCP_NODE", "").strip() or DEFAULT_T3_DESKTOP_NODE
    entry = os.environ.get("T3_ACP_MCP_ENTRYPOINT", "").strip() or DEFAULT_T3_DESKTOP_ENTRY
    if Path(node_bin).is_file() and os.access(node_bin, os.X_OK) and _entry_path_exists(entry):
        return node_bin, entry
    return None


def call_t3_acp_mcp(tool_name: str, arguments: Dict[str, Any], timeout_s: float = 15.0) -> Dict[str, Any]:
    runner = resolve_t3_acp_runner()
    if runner is None:
        raise RuntimeError("T3 ACP MCP runner is not available in this environment")
    node_bin, entry = runner
    env = dict(os.environ)
    env["ELECTRON_RUN_AS_NODE"] = "1"
    proc = subprocess.run(
        [node_bin, entry, "acp-mcp-call", tool_name, json.dumps(arguments, ensure_ascii=False)],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=True,
    )
    out = proc.stdout.strip()
    if not out:
        return {}
    parsed = json.loads(out)
    if parsed.get("isError"):
        raise RuntimeError(f"T3 ACP MCP tool '{tool_name}' returned error: {out[:400]}")
    return parsed.get("structuredContent") or parsed


def _pick_active_user_thread(threads: Sequence[Any], fallback_id: str = "") -> Optional[str]:
    for t in threads:
        if not isinstance(t, dict):
            continue
        if t.get("relationshipToParent") == "subagent":
            continue
        if t.get("createdBy") == "user" and t.get("threadId"):
            return str(t["threadId"])
    if fallback_id:
        return fallback_id
    for t in threads:
        if isinstance(t, dict) and t.get("threadId"):
            return str(t["threadId"])
    return None


def resolve_active_t3_thread_id(
    explicit_thread_id: str = "",
    project_dir: Optional[Path] = None,
) -> Optional[str]:
    chosen = (
        explicit_thread_id.strip()
        or os.environ.get("PLASTICITY_VIEWER_T3_THREAD_ID", "").strip()
        or os.environ.get("CEGIS_T3_THREAD_ID", "").strip()
    )
    if chosen:
        return chosen

    if os.environ.get("T3_ACP_MCP_ENDPOINT") and resolve_t3_acp_runner() is not None:
        try:
            listing = call_t3_acp_mcp("t3_thread_list", {"limit": 15})
            threads = listing.get("threads") or []
            if isinstance(threads, list):
                picked = _pick_active_user_thread(
                    threads,
                    fallback_id=str(listing.get("currentThreadId") or ""),
                )
                if picked:
                    return picked
        except Exception:
            pass

    t3_bin = resolve_legacy_t3_bin()
    if t3_bin is not None:
        proj = str((project_dir or Path(__file__).resolve().parent.parent).resolve())
        try:
            proc = subprocess.run(
                [str(t3_bin), "thread", "list", "--json", "--project", proj],
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            )
            parsed = json.loads(proc.stdout.strip() or "[]")
            threads = parsed if isinstance(parsed, list) else (parsed.get("threads") or [])
            if isinstance(threads, list):
                return _pick_active_user_thread(threads)
        except Exception:
            pass

    return None


def resolve_legacy_t3_bin() -> Optional[Path]:
    for env_key in ("PLASTICITY_VIEWER_T3_BIN", "CEGIS_T3_BIN"):
        env_bin = os.environ.get(env_key, "").strip()
        if env_bin:
            p = Path(env_bin)
            if p.is_file() and os.access(p, os.X_OK):
                return p
    home_bin = Path.home() / ".t3" / "bin" / "t3"
    if home_bin.is_file() and os.access(home_bin, os.X_OK):
        return home_bin
    which_bin = shutil.which("t3")
    return Path(which_bin) if which_bin else None


def build_plasticity_agent_message(
    *,
    snapshot_metas: Sequence[Dict[str, Any]],
    note: str,
    comments: List[Dict[str, Any]],
    screenshot_paths: List[str],
) -> str:
    primary = snapshot_metas[0] if snapshot_metas else {}
    p_info = (primary.get("plasticity") or {}) if isinstance(primary, dict) else {}
    file_desc = p_info.get("file_path") or p_info.get("document_id") or "Plasticity Live"
    rev = p_info.get("revision") or "(unknown)"
    crev = p_info.get("content_revision") or "(unknown)"

    shot_count = max(len(snapshot_metas), len(screenshot_paths))
    lines = [
        f"Plasticity 3D ビューアからスクリーンショット {shot_count} 枚が送信されました（対象: `{file_desc}`）。",
        f"- `revision`: `{rev}`",
        f"- `contentRevision`: `{crev}`",
    ]

    if snapshot_metas:
        lines.extend(["", f"【書き込み済みスクリーンショット ({len(snapshot_metas)} 枚)】"])
        for idx, sm in enumerate(snapshot_metas, start=1):
            ap = sm.get("annotated_png_path") or ""
            rp = sm.get("raw_png_path") or ""
            mp = sm.get("meta_json_path") or ""
            snote = str(sm.get("note") or "").strip()
            sel_parts = sm.get("selected_parts") or (
                [sm["selected_part"]] if sm.get("selected_part") else []
            )
            cam = sm.get("camera") or {}
            preset = cam.get("preset") or ("ortho" if cam.get("ortho") else "persp")
            header_bits = [f"Shot #{idx} ({preset})"]
            if sel_parts:
                header_bits.append(f"選択パーツ: {', '.join(str(x) for x in sel_parts)}")
            lines.append(f"{idx}. **{' / '.join(header_bits)}**")
            if snote:
                lines.append(f"   - メモ: {snote}")
            if ap:
                lines.append(f"   - 注記画像: `{ap}`")
            if rp:
                lines.append(f"   - 元画像: `{rp}`")
            if mp:
                lines.append(f"   - メタ JSON: `{mp}`")
    elif screenshot_paths:
        lines.extend(["", f"【スクリーンショット ({len(screenshot_paths)} 枚・絶対パス)】"])
        for sp in screenshot_paths:
            lines.append(f"- `{sp}`")

    if note.strip() and not snapshot_metas:
        lines.extend(["", "【注記メモ】", note.strip()])

    if comments:
        lines.extend(["", f"【同一 contentRevision の Face/Edge コメントピン ({len(comments)} 件)】"])
        for c in comments:
            ttype = str(c.get("target_type", "face")).lower()
            prefix = "E" if ttype == "edge" else "F"
            tid = c.get("target_id", -1)
            part_label = c.get("part_label") or c.get("part_id") or "part"
            pt = c.get("point") or [0.0, 0.0, 0.0]
            pt_str = f"({float(pt[0]):.3f}, {float(pt[1]):.3f}, {float(pt[2]):.3f}) mm"
            lines.append(f"- [{part_label}:{prefix}{tid}] {pt_str}: {c.get('text', '')}")

    return "\n".join(lines)


class SnapshotStore:
    """Thread-safe local persistence for revision-scoped pins and multi-shot Send batches."""

    def __init__(
        self,
        data_dir: Path,
        *,
        webhook_url: Optional[str] = None,
        t3_thread_id: Optional[str] = None,
    ) -> None:
        self.data_dir = data_dir.resolve()
        self.snapshots_dir = self.data_dir / "snapshots"
        self.comments_file = self.data_dir / "comments.json"
        self.snapshots_index_file = self.snapshots_dir / "index.jsonl"
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        self.webhook_url = (
            webhook_url
            or os.environ.get("PLASTICITY_VIEWER_WEBHOOK_URL", "").strip()
            or None
        )
        self.t3_thread_id = (
            t3_thread_id
            or os.environ.get("PLASTICITY_VIEWER_T3_THREAD_ID", "").strip()
            or None
        )
        self._lock = threading.RLock()

    def _load_all_comments(self) -> List[Dict[str, Any]]:
        if not self.comments_file.is_file():
            return []
        try:
            raw = json.loads(self.comments_file.read_text(encoding="utf-8"))
            return raw if isinstance(raw, list) else []
        except json.JSONDecodeError:
            return []

    def _save_all_comments(self, items: List[Dict[str, Any]]) -> None:
        tmp = self.data_dir / f".tmp.comments.{os.getpid()}.{threading.get_ident()}.json"
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.comments_file)

    def list_comments(
        self,
        *,
        project_id: Optional[str] = None,
        version: Optional[str] = None,
        content_revision: Optional[str] = None,
        part_id: Optional[str] = None,
        target_type: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            all_items = self._load_all_comments()

        matched: List[Dict[str, Any]] = []
        stale_count = 0
        for item in all_items:
            if project_id and item.get("project_id") != project_id:
                continue
            item_crev = str(item.get("content_revision") or "")
            item_ver = str(item.get("version") or "")
            if content_revision:
                if item_crev != content_revision:
                    stale_count += 1
                    continue
            elif version and version != "latest":
                if item_ver != version and item_crev != version:
                    stale_count += 1
                    continue
            if part_id and item.get("part_id") != part_id:
                continue
            if target_type and str(item.get("target_type", "")).lower() != target_type.lower():
                continue
            matched.append(item)

        return {
            "project_id": project_id or "live",
            "version": version or "latest",
            "content_revision": content_revision,
            "comments": matched,
            "stale_excluded_count": stale_count,
        }

    def add_comment(
        self,
        *,
        project_id: str,
        version: str,
        revision: str,
        content_revision: str,
        part_id: str,
        part_label: Optional[str],
        target_type: str,
        target_id: int,
        point: List[float],
        normal: List[float],
        text: str,
    ) -> Dict[str, Any]:
        ttype = (target_type or "").strip().lower()
        if ttype not in {"face", "edge"}:
            raise ValueError("target_type must be 'face' or 'edge'")
        if not isinstance(point, list) or len(point) != 3:
            raise ValueError("point must be an [x, y, z] list in mm")
        if not isinstance(normal, list) or len(normal) != 3:
            normal = [0.0, 0.0, 1.0]
        if not (revision or content_revision):
            raise ValueError("Plasticity revision / content_revision is required for topology comments")

        entry = {
            "id": f"c_{uuid.uuid4().hex[:12]}",
            "created_at": _utc_now_iso(),
            "project_id": project_id or "live",
            "version": version,
            "revision": revision,
            "content_revision": content_revision,
            "units": {"length": "mm", "angle": "deg"},
            "part_id": part_id,
            "part_label": part_label or part_id,
            "target_type": ttype,
            "target_id": int(target_id),
            "point": [round(float(point[0]), 6), round(float(point[1]), 6), round(float(point[2]), 6)],
            "normal": [round(float(normal[0]), 6), round(float(normal[1]), 6), round(float(normal[2]), 6)],
            "text": text.strip(),
        }
        with self._lock:
            items = self._load_all_comments()
            items.append(entry)
            self._save_all_comments(items)
        return entry

    def update_comment(self, comment_id: str, text: str) -> Optional[Dict[str, Any]]:
        cid = (comment_id or "").strip()
        with self._lock:
            items = self._load_all_comments()
            for item in items:
                if item.get("id") == cid:
                    item["text"] = text.strip()
                    item["updated_at"] = _utc_now_iso()
                    self._save_all_comments(items)
                    return dict(item)
        return None

    def delete_comment(self, comment_id: str) -> bool:
        cid = (comment_id or "").strip()
        with self._lock:
            items = self._load_all_comments()
            kept = [it for it in items if it.get("id") != cid]
            if len(kept) == len(items):
                return False
            self._save_all_comments(kept)
            return True

    def save_screenshot(
        self,
        *,
        annotated_png: str,
        raw_png: Optional[str],
        plasticity_status: Dict[str, Any],
        capture: dict[str, Any],
        loaded_revision: Optional[str],
        loaded_content_revision: Optional[str],
        project_id: Optional[str],
        version: Optional[str],
        part_id: Optional[str],
        note: str,
        camera: Optional[Dict[str, Any]],
        strokes: Optional[List[Dict[str, Any]]],
        selected_subfeature: Optional[Dict[str, Any]] = None,
        selected_parts: Optional[List[str]] = None,
        selected_subfeatures: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        annotated_bytes = _decode_png_input(annotated_png)
        raw_bytes = _decode_png_input(raw_png) if raw_png else annotated_bytes

        ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        short_id = uuid.uuid4().hex[:8]
        screenshot_id = f"{ts}_{short_id}"
        shot_dir = self.snapshots_dir / screenshot_id
        shot_dir.mkdir(parents=True, exist_ok=True)

        raw_path = shot_dir / "raw.png"
        ann_path = shot_dir / "annotated.png"
        meta_path = shot_dir / "meta.json"

        raw_path.write_bytes(raw_bytes)
        ann_path.write_bytes(annotated_bytes)

        live_rev = str(plasticity_status.get("revision") or "")
        live_crev = str(plasticity_status.get("contentRevision") or "")
        eff_rev = loaded_revision or capture.get("revision") or ""
        eff_crev = loaded_content_revision or capture.get("content_revision") or ""

        cam_clean = dict(camera) if isinstance(camera, dict) else {}
        visible_parts = cam_clean.get("visible_parts") if isinstance(cam_clean.get("visible_parts"), list) else []
        selected_part = cam_clean.get("selected_part")
        sel_parts_list: List[str] = []
        if isinstance(selected_parts, list):
            sel_parts_list = [str(p) for p in selected_parts if p]
        elif isinstance(cam_clean.get("selected_parts"), list):
            sel_parts_list = [str(p) for p in cam_clean["selected_parts"] if p]
        elif selected_part:
            sel_parts_list = [str(selected_part)]
        if not selected_part and sel_parts_list:
            selected_part = sel_parts_list[0]

        sub_clean: Optional[Dict[str, Any]] = None
        if isinstance(selected_subfeature, dict):
            sub_clean = {
                **selected_subfeature,
                "revision": eff_rev,
                "content_revision": eff_crev,
            }
        subs_clean: List[Dict[str, Any]] = []
        if isinstance(selected_subfeatures, list):
            for sf in selected_subfeatures:
                if isinstance(sf, dict):
                    subs_clean.append(
                        {
                            **sf,
                            "revision": eff_rev,
                            "content_revision": eff_crev,
                        }
                    )
        elif sub_clean is not None:
            subs_clean = [sub_clean]
        if sub_clean is None and subs_clean:
            sub_clean = subs_clean[0]

        meta: Dict[str, Any] = {
            "screenshot_id": screenshot_id,
            "created_at": _utc_now_iso(),
            "project_id": project_id or "live",
            "version": version or eff_crev or "latest",
            "part_id": part_id or selected_part or "main",
            "visible_parts": visible_parts,
            "selected_part": selected_part,
            "selected_parts": sel_parts_list,
            "selected_subfeature": sub_clean,
            "selected_subfeatures": subs_clean,
            "units": {"length": "mm", "angle": "deg"},
            "plasticity": {
                "document_id": capture.get("document_id"),
                "file_path": capture.get("file_path"),
                "is_dirty": capture.get("is_dirty"),
                "revision": eff_rev,
                "content_revision": eff_crev,
                "live_revision_at_send": live_rev,
                "live_content_revision_at_send": live_crev,
                "live_document_id_at_send": plasticity_status.get("documentId"),
                "content_revision_unchanged": bool(
                    capture.get("document_id") and capture["document_id"] == plasticity_status.get("documentId")
                    and eff_crev and eff_crev == live_crev
                ),
                "display_units": capture.get("plasticity_display_units") or {},
            },
            "camera": cam_clean,
            "plasticity_capture_camera_m": camera_mm_to_plasticity_capture(cam_clean),
            "note": note,
            "strokes": strokes if isinstance(strokes, list) else [],
            "raw_png_path": str(raw_path),
            "annotated_png_path": str(ann_path),
            "meta_json_path": str(meta_path),
        }

        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        with self._lock:
            with self.snapshots_index_file.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(meta, ensure_ascii=False) + "\n")

        return meta

    def recent_screenshots(self, detail: dict[str, Any]) -> list[dict[str, Any]]:
        if not detail.get("document_id") or not self.snapshots_index_file.is_file():
            return []
        recent = deque(maxlen=5)
        with self._lock, self.snapshots_index_file.open(encoding="utf-8") as index:
            for line in index:
                try:
                    shot = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(shot, dict) or not isinstance(shot.get("plasticity"), dict):
                    continue
                if any(shot.get(k) != detail.get(k) for k in ("project_id", "version")):
                    continue
                if any(
                    shot["plasticity"].get(k) != detail.get(k)
                    for k in ("document_id", "revision", "content_revision")
                ):
                    continue
                recent.append({k: shot.get(k) for k in (
                    "screenshot_id", "created_at", "annotated_png_path", "note", "strokes",
                    "selected_parts", "selected_subfeatures",
                )})
        return list(reversed(recent))

    def get_snapshot_meta(self, screenshot_id: str) -> Optional[Dict[str, Any]]:
        sid = re.sub(r"[^A-Za-z0-9._-]+", "", (screenshot_id or "").strip())
        if not sid:
            return None
        meta_path = self.snapshots_dir / sid / "meta.json"
        if not meta_path.is_file():
            return None
        return json.loads(meta_path.read_text(encoding="utf-8"))

    def notify(
        self,
        *,
        snapshot_metas: Sequence[Dict[str, Any]],
        note: str,
        comments: List[Dict[str, Any]],
        screenshot_paths: List[str],
        explicit_thread_id: str = "",
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        message = build_plasticity_agent_message(
            snapshot_metas=snapshot_metas,
            note=note,
            comments=comments,
            screenshot_paths=screenshot_paths,
        )

        webhook_sent = False
        if self.webhook_url and not dry_run:
            payload = {
                "message": message,
                "note": note,
                "screenshot_paths": screenshot_paths,
                "comments": comments,
                "snapshots": list(snapshot_metas),
            }
            req = urllib.request.Request(
                self.webhook_url,
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as _:
                webhook_sent = True

        target_tid = resolve_active_t3_thread_id(
            explicit_thread_id.strip() or (self.t3_thread_id or "").strip(),
            project_dir=self.data_dir.parent.parent,
        )
        t3_sent = False
        t3_attachments_sent = 0
        t3_error: Optional[str] = None
        if target_tid and not dry_run:
            errors: List[str] = []
            if os.environ.get("T3_ACP_MCP_ENDPOINT") and resolve_t3_acp_runner() is not None:
                # 1. Try sending real inline PNG image attachments so shots render directly in T3 chat
                candidate_pngs: List[Path] = []
                for sm in snapshot_metas:
                    ap = str(sm.get("annotated_png_path") or "").strip()
                    if ap and Path(ap).is_file():
                        candidate_pngs.append(Path(ap))
                if not candidate_pngs:
                    for sp in screenshot_paths:
                        if sp and Path(sp).is_file():
                            candidate_pngs.append(Path(sp))

                if candidate_pngs:
                    try:
                        uploaded_atts: List[Dict[str, Any]] = []
                        for idx, png_path in enumerate(candidate_pngs[:8], start=1):
                            png_bytes = png_path.read_bytes()
                            name = f"plasticity_shot_{idx}.png"
                            prep = call_t3_acp_mcp(
                                "t3_attachment_prepare_upload",
                                {
                                    "upload": {
                                        "type": "image",
                                        "name": name,
                                        "mimeType": "image/png",
                                        "sizeBytes": len(png_bytes),
                                    }
                                },
                            )
                            upload_url = str(prep.get("uploadUrl") or "").strip()
                            att_id = str(prep.get("attachmentId") or "").strip()
                            if not upload_url or not att_id:
                                raise RuntimeError("Missing uploadUrl or attachmentId from T3")
                            up_req = urllib.request.Request(
                                upload_url,
                                data=png_bytes,
                                headers={"Content-Type": "image/png"},
                                method="POST",
                            )
                            with urllib.request.urlopen(up_req, timeout=15) as _:
                                pass
                            uploaded_atts.append(
                                {
                                    "type": "image",
                                    "id": att_id,
                                    "name": name,
                                    "mimeType": "image/png",
                                    "sizeBytes": len(png_bytes),
                                }
                            )
                        call_t3_acp_mcp(
                            "t3_thread_send_attachments",
                            {
                                "threadId": target_tid,
                                "message": message,
                                "attachments": uploaded_atts,
                            },
                        )
                        t3_sent = True
                        t3_attachments_sent = len(uploaded_atts)
                    except Exception as exc:
                        errors.append(f"attachments: {exc}")

                # 2. Fallback to text-only ACP MCP t3_thread_send
                if not t3_sent:
                    try:
                        call_t3_acp_mcp(
                            "t3_thread_send",
                            {
                                "threadId": target_tid,
                                "message": message,
                                "mode": "auto",
                            },
                        )
                        t3_sent = True
                    except Exception as exc:
                        errors.append(f"acp_send: {exc}")

            # 3. Token-free CLI fallback (`~/.t3/bin/t3 thread send`)
            if not t3_sent:
                t3_bin = resolve_legacy_t3_bin()
                if t3_bin is not None:
                    try:
                        subprocess.run(
                            [str(t3_bin), "thread", "send", "--json", target_tid, "-"],
                            input=message,
                            capture_output=True,
                            text=True,
                            timeout=15,
                            check=True,
                        )
                        t3_sent = True
                    except Exception as exc:
                        errors.append(f"cli_send: {exc}")
                elif not errors:
                    errors.append("No T3 ACP runner or t3 CLI binary available")

            if not t3_sent and errors:
                t3_error = " | ".join(errors)

        return {
            "ok": True,
            "dry_run": dry_run,
            "saved_locally": True,
            "shot_count": max(len(snapshot_metas), len(screenshot_paths)),
            "webhook_sent": webhook_sent,
            "t3_sent": t3_sent,
            "t3_attachments_sent": t3_attachments_sent,
            "t3_error": t3_error,
            "thread_id": target_tid or None,
            "comment_count": len(comments),
            "screenshot_paths": screenshot_paths,
            "message": message,
        }
