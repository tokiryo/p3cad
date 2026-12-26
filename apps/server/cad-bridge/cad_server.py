#!/usr/bin/env python3
"""CAD-only local HTTP + MCP bridge for p3cad (Plasticity 26.2.7 MCP -> p3cad server).

All agent chat, provider authentication, and model catalogs are owned by p3cad's
T3 Code server (`apps/server`). This helper exclusively handles:
- Plasticity CodeMode MCP (`http://127.0.0.1:8982/mcp`) tessellation & live sync
- Revision-stamped screenshot & spatial pin persistence
- External `.plasticity` / `.step` preview loading
- `p3cad-viewer` MCP JSON-RPC endpoint (`/mcp`) for agents to inspect 3D spaces
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import parse_qs, unquote, urlparse

BRIDGE_DIR = Path(__file__).resolve().parent
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from plasticity_adapter import (  # noqa: E402
    DEFAULT_PLASTICITY_MCP_URL,
    PlasticityBusyError,
    PlasticityMCPClient,
    PlasticityMCPError,
    PlasticityRevisionMismatchError,
    PlasticitySceneAdapter,
)
from snapshot_store import SnapshotStore  # noqa: E402

MCP_PROTOCOL_VERSION = "2024-11-05"


class P3CadBridgeServer(ThreadingHTTPServer):
    """ThreadingHTTPServer scoped to PlasticitySceneAdapter + SnapshotStore."""

    daemon_threads = True

    def __init__(
        self,
        server_address: Any,
        RequestHandlerClass: Any,
        *,
        adapter: PlasticitySceneAdapter,
        store: SnapshotStore,
        plasticity_mcp_url: str = DEFAULT_PLASTICITY_MCP_URL,
    ) -> None:
        super().__init__(server_address, RequestHandlerClass)
        self.adapter = adapter
        self.store = store
        self.plasticity_mcp_url = plasticity_mcp_url

    @property
    def viewer_mcp_url(self) -> str:
        return f"http://127.0.0.1:{int(self.server_address[1])}/mcp"

    def mcp_tool_definitions(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": "viewer_list_spaces",
                "description": "List 3D CAD spaces (Live Plasticity and opened STEP/Plasticity files) in p3cad.",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "viewer_get_space",
                "description": "Read a 3D space's scene tree, parts, visibility, recent marked-up screenshots, and spatial pins.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "project_id": {
                            "type": "string",
                            "description": "'live' or imported project_id (e.g. 'drop-...')",
                        },
                    },
                },
            },
            {
                "name": "viewer_open_cad",
                "description": "Open a local CAD file (.step, .stp, .plasticity, .x_t) in p3cad.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Absolute path to the CAD file"},
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "viewer_set_visibility",
                "description": "Hide or unhide bodies (integer IDs) or groups (string keys) in Live Plasticity sync.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "hide_refs": {"type": "array", "items": {"type": ["integer", "string"]}},
                        "unhide_refs": {"type": "array", "items": {"type": ["integer", "string"]}},
                        "expected_revision": {
                            "type": "string",
                            "minLength": 1,
                            "description": "Use the revision from viewer_get_space for the live document.",
                        },
                    },
                    "required": ["expected_revision"],
                },
            },
        ]

    def _call_mcp_tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if name == "viewer_list_spaces":
            proj_info = self.adapter.list_projects(fast=True)
            return {
                "projects": proj_info.get("projects") or [],
                "plasticity_mcp_url": self.plasticity_mcp_url,
                "viewer_mcp_url": self.viewer_mcp_url,
            }

        if name == "viewer_get_space":
            pid = str(args.get("project_id") or "").strip() or "live"
            detail = self.adapter.get_version_detail(pid, "latest")
            crev = str(detail.get("content_revision") or "")
            comments = self.store.list_comments(
                project_id=detail["project_id"],
                version=detail["version"],
                content_revision=crev or None,
            )
            return {
                "project_id": detail["project_id"],
                "title": detail.get("title", pid),
                "revision": detail.get("revision"),
                "content_revision": crev,
                "source_path": detail.get("source_path"),
                "parts": detail.get("parts") or [],
                "scene_tree": detail.get("scene_tree") or [],
                "comments": comments.get("comments") or [],
                "screenshots": self.store.recent_screenshots(detail),
            }

        if name == "viewer_open_cad":
            raw_path = str(args.get("path") or "").strip()
            if not raw_path:
                raise ValueError("Missing 'path'")
            detail = self.adapter.import_external_cad_path(raw_path)
            return {
                "project_id": detail["project_id"],
                "title": detail.get("title", Path(raw_path).name),
                "version": detail["version"],
                "part_count": len(detail.get("parts") or []),
                "source_path": detail.get("source_path"),
                "revision": detail.get("revision"),
                "content_revision": detail.get("content_revision"),
            }

        if name == "viewer_set_visibility":
            expected = args.get("expected_revision")
            if not isinstance(expected, str) or not expected.strip():
                raise ValueError("Pass expected_revision from viewer_get_space for the live document")
            hide_refs = args.get("hide_refs") if isinstance(args.get("hide_refs"), list) else []
            unhide_refs = args.get("unhide_refs") if isinstance(args.get("unhide_refs"), list) else []
            return self.adapter.set_plasticity_visibility(
                hide_refs=hide_refs,
                unhide_refs=unhide_refs,
                expected_revision=expected,
            )

        raise KeyError(f"Unknown tool: {name}")

    def handle_mcp_jsonrpc(self, payload: Any) -> Optional[Any]:
        if isinstance(payload, list):
            replies = [r for item in payload if (r := self._handle_single_mcp_rpc(item)) is not None]
            return replies or None
        return self._handle_single_mcp_rpc(payload)

    def _handle_single_mcp_rpc(self, req: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(req, dict):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
        method = str(req.get("method") or "")
        req_id = req.get("id")
        params = req.get("params") if isinstance(req.get("params"), dict) else {}

        if req_id is None and method.startswith("notifications/"):
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "p3cad-viewer", "version": "0.1.0"},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": self.mcp_tool_definitions()},
            }

        if method == "tools/call":
            tname = str(params.get("name") or "")
            targs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            try:
                out = self._call_mcp_tool(tname, targs)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                        "isError": False,
                    },
                }
            except KeyError as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": str(exc)},
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                        "isError": True,
                    },
                }

        if req_id is None:
            return None
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }


class P3CadBridgeHandler(BaseHTTPRequestHandler):
    server: P3CadBridgeServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _read_body(self) -> bytes:
        raw_len = self.headers.get("Content-Length") or "0"
        try:
            length = max(0, int(raw_len))
        except ValueError:
            length = 0
        if length == 0:
            return b""
        return self.rfile.read(length)

    def _send_bytes(
        self,
        status: int,
        content_type: str,
        payload: bytes,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self.send_response(int(status))
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    def _send_json(self, status: int, obj: Any) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, "application/json; charset=utf-8", raw)

    def _send_gzip_json_bytes(self, gz_bytes: bytes) -> None:
        accept = (self.headers.get("Accept-Encoding") or "").lower()
        if "gzip" in accept:
            self._send_bytes(
                HTTPStatus.OK,
                "application/json; charset=utf-8",
                gz_bytes,
                {"Content-Encoding": "gzip"},
            )
            return
        plain = gzip.decompress(gz_bytes)
        self._send_bytes(HTTPStatus.OK, "application/json; charset=utf-8", plain)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/api/health":
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "service": "p3cad-bridge",
                    "plasticity_mcp_url": self.server.plasticity_mcp_url,
                    "viewer_mcp_url": self.server.viewer_mcp_url,
                },
            )
            return

        if path == "/mcp":
            self._send_json(
                HTTPStatus.OK,
                {
                    "name": "p3cad-viewer",
                    "version": "0.1.0",
                    "protocol": "mcp-streamable-http",
                    "tools": [t["name"] for t in self.server.mcp_tool_definitions()],
                },
            )
            return

        if path == "/api/live-sync":
            known_rev = qs.get("known_revision", [""])[0].strip()
            known_gfp = qs.get("known_geom_fp", [""])[0].strip()
            try:
                payload = self.server.adapter.poll_live_sync(
                    known_revision=known_rev,
                    known_geom_fp=known_gfp,
                    document_id=qs.get("document_id", [""])[0],
                    source_path=qs.get("source_path", [""])[0],
                    upload_id=qs.get("upload_id", [""])[0],
                )
                self._send_json(HTTPStatus.OK, payload)
            except PlasticityBusyError as exc:
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "changed": False, "busy": True, "detail": str(exc)},
                )
            except PlasticityMCPError as exc:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})
            return

        if path == "/api/status":
            try:
                st = self.server.adapter.get_status()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "plasticity": st,
                        "units": {"length": "mm", "angle": "deg"},
                    },
                )
            except PlasticityMCPError as exc:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)})
            return

        if path == "/api/models":
            self._send_json(HTTPStatus.OK, {"models": []})
            return

        if path == "/api/projects":
            try:
                fast = qs.get("fast", ["0"])[0].strip() in {"1", "true"}
                self._send_json(HTTPStatus.OK, self.server.adapter.list_projects(fast=fast))
            except PlasticityBusyError as exc:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc), "busy": True})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return

        m_ver = re.fullmatch(
            r"/api/projects/([A-Za-z0-9._-]+)/versions/([A-Za-z0-9._-]+)",
            path,
        )
        if m_ver:
            pid, ver = unquote(m_ver.group(1)), unquote(m_ver.group(2))
            try:
                detail = self.server.adapter.get_version_detail(pid, ver)
                self._send_json(HTTPStatus.OK, detail)
            except FileNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except PlasticityBusyError as exc:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc), "busy": True})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        m_proj = re.fullmatch(r"/api/projects/([A-Za-z0-9._-]+)", path)
        if m_proj:
            pid = unquote(m_proj.group(1))
            try:
                detail = self.server.adapter.get_version_detail(pid, "latest")
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "project_id": detail["project_id"],
                        "title": detail.get("title", pid),
                        "latest_version": detail["version"],
                        "versions": [detail["version"]],
                        "revision": detail.get("revision"),
                        "content_revision": detail.get("content_revision"),
                    },
                )
            except FileNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        if path == "/api/mesh":
            project_id = qs.get("project_id", ["live"])[0].strip() or "live"
            version = qs.get("version", ["latest"])[0].strip() or "latest"
            part_id = qs.get("part_id", [""])[0].strip() or None
            if project_id == "__legacy__":
                project_id = "live"
            try:
                gz_bytes = self.server.adapter.get_part_mesh_gz(project_id, version, part_id)
                self._send_gzip_json_bytes(gz_bytes)
            except FileNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except PlasticityBusyError as exc:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc), "busy": True})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return

        if path == "/api/comments":
            project_id = qs.get("project_id", ["live"])[0].strip() or "live"
            if project_id == "__legacy__":
                project_id = "live"
            version = qs.get("version", ["latest"])[0].strip() or "latest"
            part_id = qs.get("part_id", [""])[0].strip() or None
            target_type = qs.get("target_type", [""])[0].strip() or None
            try:
                detail = self.server.adapter.get_version_detail(project_id, version)
                payload = self.server.store.list_comments(
                    project_id=detail["project_id"],
                    version=detail["version"],
                    content_revision=str(detail.get("content_revision") or ""),
                    part_id=part_id,
                    target_type=target_type,
                )
                self._send_json(HTTPStatus.OK, payload)
            except FileNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/mcp":
            try:
                rpc_payload = json.loads(self._read_body().decode("utf-8"))
                rpc_reply = self.server.handle_mcp_jsonrpc(rpc_payload)
                if rpc_reply is None:
                    self._send_bytes(HTTPStatus.ACCEPTED, "application/json", b"")
                else:
                    self._send_json(HTTPStatus.OK, rpc_reply)
            except Exception as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}},
                )
            return

        if path == "/api/upload":
            try:
                raw_name = unquote(qs.get("name", ["upload.step"])[0])
                raw_title = unquote(qs.get("title", [""])[0]).strip() or None
                body = self._read_body()
                detail = self.server.adapter.import_external_cad_bytes(
                    raw_name,
                    body,
                    display_title=raw_title,
                )
                self._send_json(
                    HTTPStatus.CREATED,
                    {
                        "project_id": detail["project_id"],
                        "title": detail.get("title", raw_name),
                        "version": detail["version"],
                        "part_count": len(detail.get("parts") or []),
                        "revision": detail.get("revision"),
                        "content_revision": detail.get("content_revision"),
                    },
                )
            except PlasticityBusyError as exc:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc), "busy": True})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        if path == "/api/open-path":
            try:
                req = json.loads(self._read_body().decode("utf-8"))
                raw_path = str(req.get("path", "")).strip()
                if not raw_path:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Missing 'path'"})
                    return
                detail = self.server.adapter.import_external_cad_path(raw_path)
                self._send_json(
                    HTTPStatus.CREATED,
                    {
                        "project_id": detail["project_id"],
                        "title": detail.get("title", Path(raw_path).name),
                        "version": detail["version"],
                        "part_count": len(detail.get("parts") or []),
                        "source_path": detail.get("source_path"),
                        "revision": detail.get("revision"),
                        "content_revision": detail.get("content_revision"),
                    },
                )
            except FileNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except PlasticityBusyError as exc:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc), "busy": True})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        if path == "/api/comments":
            try:
                req = json.loads(self._read_body().decode("utf-8"))
                project_id = str(req.get("project_id", "")).strip() or "live"
                if project_id == "__legacy__":
                    project_id = "live"
                version = str(req.get("version", "")).strip() or "latest"
                detail = self.server.adapter.get_version_detail(project_id, version)

                part_id = str(req.get("part_id", "")).strip() or (
                    detail["parts"][0]["part_id"] if detail.get("parts") else "main"
                )
                part_label = part_id
                for pt_info in detail.get("parts") or []:
                    if pt_info.get("part_id") == part_id:
                        part_label = str(pt_info.get("label") or part_id)
                        break

                entry = self.server.store.add_comment(
                    project_id=detail["project_id"],
                    version=detail["version"],
                    revision=str(req.get("revision") or detail.get("revision") or ""),
                    content_revision=str(
                        req.get("content_revision") or detail.get("content_revision") or ""
                    ),
                    part_id=part_id,
                    part_label=part_label,
                    target_type=str(req.get("target_type", "")).strip().lower(),
                    target_id=int(req.get("target_id", -1)),
                    point=req.get("point", [0.0, 0.0, 0.0]),
                    normal=req.get("normal", [0.0, 0.0, 1.0]),
                    text=str(req.get("text", "")),
                )
                self._send_json(HTTPStatus.CREATED, entry)
            except FileNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        if path == "/api/screenshots":
            try:
                req = json.loads(self._read_body().decode("utf-8"))
                annotated_raw = (
                    req.get("annotated_png")
                    or req.get("annotatedDataUrl")
                    or req.get("annotated_png_base64")
                )
                if not annotated_raw:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Missing annotated_png payload"})
                    return
                raw_capture = (
                    req.get("raw_png")
                    or req.get("rawDataUrl")
                    or req.get("raw_png_base64")
                )
                try:
                    live_status = self.server.adapter.get_status()
                except PlasticityMCPError:
                    live_status = {}

                project_id = str(req.get("project_id") or "").strip() or "live"
                version = str(req.get("version") or "").strip()
                revision = str(req.get("revision") or "").strip()
                content_revision = str(req.get("content_revision") or "").strip()
                document_id = req.get("document_id")
                capture = {}
                if version and version != "latest":
                    try:
                        detail = self.server.adapter.get_version_detail(project_id, version)
                    except FileNotFoundError:
                        pass
                    else:
                        if (
                            detail.get("project_id") == project_id and detail.get("version") == version
                            and (not document_id or document_id == detail.get("document_id"))
                            and (not content_revision or content_revision == detail.get("content_revision"))
                            and (not revision or revision == detail.get("revision"))
                        ):
                            capture = detail
                if document_id:
                    capture = {
                        **capture,
                        "document_id": document_id,
                        "file_path": req.get("file_path") or capture.get("file_path"),
                    }

                saved = self.server.store.save_screenshot(
                    annotated_png=annotated_raw,
                    raw_png=raw_capture,
                    plasticity_status=live_status,
                    capture=capture,
                    loaded_revision=revision or None,
                    loaded_content_revision=content_revision or None,
                    project_id=project_id,
                    version=version or None,
                    part_id=str(req.get("part_id", "")).strip() or None,
                    note=str(req.get("note", "")).strip(),
                    camera=req.get("camera") if isinstance(req.get("camera"), dict) else None,
                    strokes=req.get("strokes") if isinstance(req.get("strokes"), list) else None,
                    selected_subfeature=(
                        req.get("selected_subfeature")
                        if isinstance(req.get("selected_subfeature"), dict)
                        else None
                    ),
                    selected_parts=(
                        req.get("selected_parts")
                        if isinstance(req.get("selected_parts"), list)
                        else None
                    ),
                    selected_subfeatures=(
                        req.get("selected_subfeatures")
                        if isinstance(req.get("selected_subfeatures"), list)
                        else None
                    ),
                )
                self._send_json(HTTPStatus.CREATED, saved)
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        if path == "/api/plasticity/visibility":
            try:
                req = json.loads(self._read_body().decode("utf-8"))
                hide_refs = req.get("hide_refs") if isinstance(req.get("hide_refs"), list) else []
                unhide_refs = req.get("unhide_refs") if isinstance(req.get("unhide_refs"), list) else []
                expected_rev = str(req.get("expected_revision", "")).strip() or None
                out = self.server.adapter.set_plasticity_visibility(
                    hide_refs=hide_refs,
                    unhide_refs=unhide_refs,
                    expected_revision=expected_rev,
                )
                self._send_json(HTTPStatus.OK, out)
            except PlasticityRevisionMismatchError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": str(exc)})
            except PlasticityBusyError as exc:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc), "busy": True})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
            return

        if path == "/api/plasticity/viewport":
            try:
                req = json.loads(self._read_body().decode("utf-8"))
                view = str(req.get("view", "")).strip()
                fit = str(req.get("fit", "all")).strip() or "all"
                expected_rev = str(req.get("expected_revision", "")).strip()
                out = self.server.adapter.sync_plasticity_viewport(
                    view,
                    expected_revision=expected_rev,
                    fit=fit,
                )
                self._send_json(HTTPStatus.OK, out)
            except PlasticityRevisionMismatchError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": str(exc)})
            except PlasticityBusyError as exc:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc), "busy": True})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_PATCH(self) -> None:
        parsed = urlparse(self.path)
        m = re.fullmatch(r"/api/comments/([A-Za-z0-9_-]+)", parsed.path)
        if not m:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        cid = m.group(1)
        try:
            req = json.loads(self._read_body().decode("utf-8"))
            text = str(req.get("text", "")).strip()
            if not text:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Empty text"})
                return
            updated = self.server.store.update_comment(cid, text)
            if updated is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Comment not found"})
                return
            self._send_json(HTTPStatus.OK, updated)
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        m = re.fullmatch(r"/api/comments/([A-Za-z0-9_-]+)", parsed.path)
        if not m:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        cid = m.group(1)
        if not self.server.store.delete_comment(cid):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Comment not found"})
            return
        self._send_json(HTTPStatus.OK, {"deleted": cid})


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="p3cad Plasticity CAD HTTP + MCP bridge")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--mcp-url", default=os.environ.get("P3CAD_PLASTICITY_MCP_URL", DEFAULT_PLASTICITY_MCP_URL))
    ap.add_argument("--data-dir", type=Path, required=True)
    args = ap.parse_args(argv)

    ddir = args.data_dir.resolve()
    ddir.mkdir(parents=True, exist_ok=True)
    adapter = PlasticitySceneAdapter(
        data_dir=ddir,
        client=PlasticityMCPClient(mcp_url=args.mcp_url),
    )
    store = SnapshotStore(data_dir=ddir)
    server = P3CadBridgeServer(
        (args.host, args.port),
        P3CadBridgeHandler,
        adapter=adapter,
        store=store,
        plasticity_mcp_url=args.mcp_url,
    )
    actual_port = int(server.server_address[1])
    print(
        json.dumps(
            {
                "ready": True,
                "host": args.host,
                "port": actual_port,
                "origin": f"http://{args.host}:{actual_port}",
                "mcpUrl": f"http://{args.host}:{actual_port}/mcp",
            }
        ),
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
