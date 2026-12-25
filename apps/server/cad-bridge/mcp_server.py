#!/usr/bin/env python3
"""Stdio MCP proxy for p3cad-viewer HTTP MCP endpoint."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def main() -> int:
    ap = argparse.ArgumentParser(description="p3cad-viewer stdio MCP bridge")
    ap.add_argument(
        "--viewer-mcp-url",
        default=os.environ.get("P3CAD_VIEWER_MCP_URL", "http://127.0.0.1:8790/mcp"),
    )
    args = ap.parse_args()

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req_obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        req = urllib.request.Request(
            args.viewer_mcp_url,
            data=json.dumps(req_obj, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read().decode("utf-8").strip()
                if body:
                    sys.stdout.write(body + "\n")
                    sys.stdout.flush()
        except urllib.error.URLError as exc:
            req_id = req_obj.get("id") if isinstance(req_obj, dict) else None
            if req_id is not None:
                err_reply = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32000,
                        "message": f"p3cad viewer bridge not reachable at {args.viewer_mcp_url}: {exc}",
                    },
                }
                sys.stdout.write(json.dumps(err_reply) + "\n")
                sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
