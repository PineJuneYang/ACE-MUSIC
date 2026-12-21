"""Verify the deletion HTTP contract without loading GPU models."""

import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from studio.catalog import Catalog
from studio.server import create_app


class DeleteTrackApiTests(unittest.TestCase):
    """Use real local catalogs while replacing model and worker startup."""

    def setUp(self):
        """Make a test-only app with one downloadable audio file."""
        stack = self.enterContext(ExitStack())
        directory = stack.enter_context(TemporaryDirectory())
        self.outputs = Path(directory) / "outputs"
        self.catalog = Catalog(self.outputs / "studio", self.outputs)
        self.path = self.outputs / "track.wav"
        sf.write(self.path, np.zeros(800), 8000)
        self.catalog.add_track("track", self.path, "作品", {})
        stack.enter_context(patch("studio.server.Catalog", return_value=self.catalog))
        stack.enter_context(patch("studio.server.OUTPUTS", self.outputs))
        stack.enter_context(patch("studio.server.Engine"))
        stack.enter_context(patch("studio.server.ThreadPoolExecutor"))
        self.client = stack.enter_context(TestClient(create_app(), base_url="http://127.0.0.1"))

    def test_delete_removes_track_and_download(self):
        """Return success and immediately hide deleted tracks from every read API."""
        self.assertEqual(self.client.get("/api/audio/track").status_code, 200)
        response = self.client.delete("/api/tracks/track")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})
        self.assertFalse(self.path.exists())
        self.assertEqual(self.client.get("/api/state").json()["tracks"], [])
        self.assertEqual(self.client.get("/api/audio/track").status_code, 404)
        self.assertEqual(self.client.delete("/api/tracks/track").status_code, 404)

    def test_active_source_conflict(self):
        """Return a readable conflict instead of deleting an active source."""
        self.catalog.add_job("job", {"source": "track"})
        response = self.client.delete("/api/tracks/track")
        self.assertEqual(response.status_code, 409)
        self.assertIn("生成任务", response.json()["detail"])
        self.assertTrue(self.path.exists())

    def test_untrusted_origin_cannot_delete(self):
        """Keep the existing loopback write protection on the new endpoint."""
        response = self.client.delete("/api/tracks/track", headers={"Origin": "https://example.org"})
        self.assertEqual(response.status_code, 403)
        self.assertTrue(self.path.exists())

    def test_filesystem_failure_returns_readable_error(self):
        """Do not expose filesystem details or remove the record after an unlink error."""
        with patch.object(Path, "unlink", side_effect=PermissionError("private path")):
            response = self.client.delete("/api/tracks/track")
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("private path", response.json()["detail"])
        self.assertTrue(self.path.exists())

    def test_deleted_source_race_returns_not_found(self):
        """Translate a source deleted during submission into an HTTP error."""
        with patch.object(self.catalog, "add_job", side_effect=KeyError("track")):
            response = self.client.post("/api/jobs", json={
                "mode": "reference", "source": "track", "prompt": "Piano",
            })
        self.assertEqual(response.status_code, 404)
        self.assertIn("源音频已删除", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
