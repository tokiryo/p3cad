import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from plasticity_adapter import PlasticitySceneAdapter, PlasticityUnavailableError


class UploadSuffixTest(unittest.TestCase):
    def offline_adapter(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        adapter = PlasticitySceneAdapter(Path(directory.name))
        adapter.client.execute_readonly = Mock(side_effect=PlasticityUnavailableError("offline"))
        return adapter

    def test_step_fallback_with_a_cold_cache(self):
        for name, expected in [
            ("部品.step", "upload.step"),
            ("設計.stp", "upload.stp"),
            ("組立.STEP", "upload.STEP"),
            ("A 1.step", "A_1.step"),
        ]:
            with self.subTest(name=name), patch("plasticity_adapter._cegitsu_step_mesh") as mesh:
                def read_step(path):
                    self.assertEqual(path.name, expected)
                    self.assertEqual(path.read_bytes(), b"cad")
                    return {"bbox_min": [0] * 3, "bbox_max": [1] * 3}

                mesh.side_effect = read_step
                result = self.offline_adapter().import_external_cad_bytes(name, b"cad")
                mesh.assert_called_once()
                self.assertEqual(result["backend"], "cegitsu")
                self.assertEqual(result["title"], name)

    def test_non_step_uploads_do_not_use_cegitsu(self):
        for name in ["設計.plasticity", "other.x_t", "a.step_", "a"]:
            with self.subTest(name=name), patch("plasticity_adapter._cegitsu_step_mesh") as mesh:
                with self.assertRaises(PlasticityUnavailableError):
                    self.offline_adapter().import_external_cad_bytes(name, b"cad")
                mesh.assert_not_called()
