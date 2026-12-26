import gzip
import json
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cad_server import P3CadBridgeHandler, P3CadBridgeServer
from plasticity_adapter import (
    PlasticityBusyError,
    PlasticityMCPClient,
    PlasticitySceneAdapter,
    PlasticityUnavailableError,
)
from snapshot_store import SnapshotStore


class ViewerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.status = {
            "documentId": "A",
            "filePath": "/A.plasticity",
            "revision": "rA",
            "contentRevision": "cA",
        }
        self.client = PlasticityMCPClient()
        self.client.status = lambda: self.status.copy()
        self.adapter = PlasticitySceneAdapter(self.root, self.client)
        self.server = P3CadBridgeServer(
            ("127.0.0.1", 0), P3CadBridgeHandler, adapter=self.adapter, store=SnapshotStore(self.root)
        )
        self.addCleanup(self.server.server_close)
        self.y = 0.25
        self.adapter._run_open_scene_probe = self.probe

    def probe(self, *, include_facets, facet_body_ids=None):
        val = {
            "entries": [{"bodyId": 1, "geomSig": "same topology and bounds"}],
            "sceneTree": [{"label": self.status["documentId"]}],
        }
        if include_facets:
            val["bodies"] = [
                {
                    "bodyId": 1,
                    "positions": [0, 0, 0, 0.001, self.y / 1000, 0, 0, 0.001, 0],
                    "indices": [0, 1, 2],
                }
            ]
        return {"revision": self.status["revision"], "value": val}

    def rpc(self, name, **args):
        response = self.server.handle_mcp_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": args},
            }
        )
        return response["result"]

    def space(self):
        result = self.rpc("viewer_get_space")
        self.assertFalse(result["isError"], result)
        return json.loads(result["content"][0]["text"])

    def http(self, path, body=None, expected=201):
        conn = HTTPConnection(*self.server.server_address, timeout=5)
        with closing(conn):
            worker = threading.Thread(target=self.server.handle_request)
            worker.start()
            conn.request("GET" if body is None else "POST", path, json.dumps(body) if body else None)
            response = conn.getresponse()
            data = json.loads(response.read())
            worker.join(5)
            self.assertEqual(response.status, expected, data)
            return data

    def shot(self, **overrides):
        return self.http(
            "/api/screenshots",
            {
                "annotated_png": "iVBORw0KGgo=",
                "note": "check edge",
                "strokes": [{"tool": "pen"}],
                "project_id": "live",
                "version": "cA",
                "revision": "rA",
                "content_revision": "cA",
                **overrides,
            },
        )

    def test_busy_never_returns_a_different_document_or_stale_revision(self):
        self.assertEqual(self.space()["scene_tree"], [{"label": "A"}])
        with patch.object(self.adapter, "_run_open_scene_probe", side_effect=PlasticityBusyError("busy")):
            self.assertEqual(self.space()["revision"], "rA")
            self.status.update(documentId="B", filePath="/B.plasticity")
            self.assertTrue(self.rpc("viewer_get_space")["isError"])
            self.status.update(revision="rB", contentRevision="cB")
            self.assertTrue(self.http("/api/projects/live/versions/latest", expected=503)["busy"])
            self.status.update(documentId="A", contentRevision="cA")
            self.assertTrue(self.rpc("viewer_get_space")["isError"])

    def test_visibility_requires_the_revision_returned_by_the_live_space(self):
        schema = next(
            t["inputSchema"]
            for t in self.server.mcp_tool_definitions()
            if t["name"] == "viewer_set_visibility"
        )
        self.assertIn("expected_revision", schema["required"])
        revision = self.space()["revision"]
        with patch.object(self.client, "call_tool", return_value={"revision": "r2"}) as execute:
            for args in ({}, {"expected_revision": "old"}):
                self.assertTrue(self.rpc("viewer_set_visibility", hide_refs=[1], **args)["isError"])
            execute.assert_not_called()
            result = self.rpc("viewer_set_visibility", hide_refs=[1], expected_revision=revision)
            self.assertFalse(result["isError"], result)
            execute.assert_called_once()
            self.assertEqual(execute.call_args.args[1]["expectedRevision"], revision)

    def test_copies_share_mesh_but_keep_their_own_history_and_watcher(self):
        x, y = self.root / "X.step", self.root / "Y.step"
        for source in (x, y):
            source.write_bytes(b"same STEP")
        mesh = {"bbox_min": [0, 0, 0], "bbox_max": [1, 1, 0]}
        with (
            patch.object(self.client, "status", side_effect=PlasticityUnavailableError()),
            patch.object(self.client, "execute_readonly", side_effect=PlasticityUnavailableError()),
            patch("plasticity_adapter._cegitsu_step_mesh", return_value=mesh) as tessellate,
        ):
            self.adapter.import_external_cad_bytes("A.step", x.read_bytes())
            a, b = map(self.adapter.import_external_cad_path, (x, y))
            z = self.adapter.import_external_cad_bytes("Z.step", x.read_bytes())
            tessellate.assert_called_once()
            self.assertEqual(z["title"], "Z.step")
            self.assertIsNone(z["source_path"])
            self.assertEqual(z["scene_tree"][0]["name"], "Z.step")
            self.assertNotEqual(a["project_id"], b["project_id"])
            self.assertNotEqual(a["document_id"], b["document_id"])
            self.assertEqual(self.adapter.get_version_detail(a["project_id"])["source_path"], str(x))
            self.assertEqual(
                self.adapter.get_part_mesh_gz(a["project_id"], "v1", "p1"),
                self.adapter.get_part_mesh_gz(b["project_id"], "v1", "p1"),
            )
            titles = {p["title"] for p in self.adapter.list_projects(fast=True)["projects"]}
            self.assertEqual(titles, {"A.step", "X.step", "Y.step", "Z.step"})
            x.write_bytes(b"changed")
            for item, path, changed in ((a, x, True), (b, y, False), (b, x, False)):
                poll = self.adapter.poll_live_sync(upload_id=item["document_id"], source_path=str(path))
                self.assertEqual(poll["source_changed"], changed)

    def test_screenshot_uses_captured_manifest_even_after_document_switch(self):
        self.space()
        self.status.update(documentId="B", filePath="/B.plasticity", revision="rB", contentRevision="cB")
        shot = self.shot()["plasticity"]
        self.assertEqual((shot["document_id"], shot["file_path"]), ("A", "/A.plasticity"))
        self.assertEqual(shot["live_revision_at_send"], "rB")
        self.assertFalse(shot["content_revision_unchanged"])
        unknown = self.shot(version="missing")["plasticity"]
        self.assertIsNone(unknown["document_id"])
        self.assertIsNone(unknown["file_path"])
        captured = self.shot(version="missing", document_id="A", file_path="/A.plasticity")
        self.assertEqual(captured["plasticity"]["document_id"], "A")

    def test_recent_screenshots_are_scoped_bounded_and_newest_first(self):
        self.assertEqual(self.space()["screenshots"], [])
        ids = [self.shot()["screenshot_id"] for _ in range(6)]
        self.shot(document_id="B")
        self.shot(project_id="other", document_id="A")
        self.shot(version="other", document_id="A")
        self.shot(revision="old", document_id="A")
        self.shot(content_revision="old", document_id="A")
        shots = self.space()["screenshots"]
        self.assertEqual([s["screenshot_id"] for s in shots], ids[:0:-1])
        self.assertEqual(shots[0]["note"], "check edge")
        self.assertEqual(shots[0]["strokes"], [{"tool": "pen"}])
        self.assertTrue(Path(shots[0]["annotated_png_path"]).is_file())

    def mesh_y(self, version):
        mesh = json.loads(gzip.decompress(self.adapter.get_part_mesh_gz("live", version, "b1")))
        return mesh["positions"][4]

    def test_same_signature_does_not_mask_changed_vertices_or_document(self):
        first = self.adapter.ensure_live_snapshot()
        self.status.update(revision="r2", contentRevision="c2")
        self.y = 0.75
        second = self.adapter.poll_live_sync(known_revision="rA", known_geom_fp=first["geometry_fingerprint"])
        self.assertTrue(second["geometry_changed"])
        self.assertEqual(self.mesh_y("c2"), 0.75)
        self.status.update(documentId="B")
        self.y = 0.5
        other = self.adapter.ensure_live_snapshot()
        self.assertEqual(self.mesh_y(other["version"]), 0.5)
        self.assertEqual(self.mesh_y("c2"), 0.75)

    def test_edit_between_probes_retries_before_writing_any_cache(self):
        def edited(**options):
            if options["include_facets"]:
                self.status.update(revision="r2", contentRevision="c2")
                self.y = 0.75
            return self.probe(**options)

        with patch.object(self.adapter, "_run_open_scene_probe", side_effect=edited):
            live = self.adapter.ensure_live_snapshot()
        self.assertEqual((live["revision"], live["content_revision"]), ("r2", "c2"))
        self.assertFalse((self.adapter.cache_dir / "cA").exists())
        self.assertEqual(self.mesh_y("c2"), 0.75)
        self.status.update(revision="rA", contentRevision="cA")
        self.y = 0.25
        self.adapter.ensure_live_snapshot()
        self.assertEqual(self.mesh_y("cA"), 0.25)

    def test_visibility_only_change_reuses_facets_for_same_document_and_content(self):
        before = self.adapter.ensure_live_snapshot()
        self.status["revision"] = "visibility-only"
        with patch.object(self.adapter, "_run_open_scene_probe", wraps=self.probe) as probe:
            after = self.adapter.ensure_live_snapshot()
        probe.assert_called_once_with(include_facets=False)
        self.assertEqual(before["geometry_fingerprint"], after["geometry_fingerprint"])
        self.assertEqual(self.mesh_y(after["version"]), 0.25)

    def test_repeated_document_changes_without_probe_ids_leave_no_snapshot(self):
        def switched(**options):
            result = self.probe(**options)
            if options["include_facets"]:
                self.status["documentId"] += "B"
            return result

        with (
            patch.object(self.adapter, "_run_open_scene_probe", side_effect=switched),
            self.assertRaises(PlasticityBusyError),
        ):
            self.adapter.ensure_live_snapshot()
        self.assertFalse(list(self.adapter.cache_dir.rglob("*.gz")))
        self.assertFalse(list(self.adapter.cache_dir.rglob("manifest.json")))
