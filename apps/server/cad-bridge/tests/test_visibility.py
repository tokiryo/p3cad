import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from cad_server import P3CadBridgeHandler, P3CadBridgeServer
from plasticity_adapter import PlasticitySceneAdapter


class VisibilityTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        adapter = PlasticitySceneAdapter(Path(directory))
        adapter.client.status = Mock(return_value={"revision": "rA", "contentRevision": "cA"})
        self.execute = adapter.client.call_tool = Mock(return_value={"revision": "rB"})
        self.server = self.enterContext(P3CadBridgeServer(
            ("127.0.0.1", 0), P3CadBridgeHandler, adapter=adapter, store=Mock()
        ))

    def rpc(self, method, **params):
        return self.server.handle_mcp_jsonrpc({
            "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
        })["result"]

    def visibility(self, **arguments):
        return self.rpc("tools/call", name="viewer_set_visibility", arguments=arguments)

    def test_tool_requires_a_revision(self):
        tools = self.rpc("tools/list")["tools"]
        schema = next(t for t in tools if t["name"] == "viewer_set_visibility")["inputSchema"]
        self.assertIn("expected_revision", schema["required"])
        self.assertEqual(schema["properties"]["expected_revision"]["type"], "string")

    def test_current_revision_reaches_execute_once(self):
        result = self.visibility(hide_refs=[1], unhide_refs=["group"], expected_revision="rA")
        self.assertFalse(result["isError"])
        self.assertEqual(json.loads(result["content"][0]["text"])["revision"], "rB")
        self.execute.assert_called_once()
        name, args = self.execute.call_args.args
        self.assertEqual(name, "execute")
        self.assertEqual(args["expectedRevision"], "rA")
        self.assertFalse(args["preview"])

    def test_stale_revision_cannot_change_visibility(self):
        result = self.visibility(hide_refs=[1], expected_revision="old")
        self.assertTrue(result["isError"])
        self.assertIn("Revision mismatch", result["content"][0]["text"])
        self.execute.assert_not_called()

    def test_missing_or_invalid_revision_cannot_change_visibility(self):
        for args in [{}, {"expected_revision": " "}, {"expected_revision": 1}]:
            with self.subTest(args=args):
                result = self.visibility(hide_refs=[1], **args)
                self.assertTrue(result["isError"])
                self.assertIn("expected_revision", result["content"][0]["text"])
                self.execute.assert_not_called()
