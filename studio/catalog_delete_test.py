"""Exercise permanent track deletion using isolated audio files and catalogs."""

import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import soundfile as sf

from studio.catalog import Catalog


class TrackDeletionTests(unittest.TestCase):
    """Protect active sources, unrelated files, and persisted deletion records."""

    def setUp(self):
        """Create a real catalog and two short tracks outside the user library."""
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.outputs = self.root / "outputs"
        self.catalog = Catalog(self.outputs / "studio", self.outputs)
        self.path = self.outputs / "track.wav"
        sf.write(self.path, np.zeros(800), 8000)
        self.catalog.add_track("track", self.path, "作品", {"mode": "create"})

    def test_delete_persists_and_removes_audio_and_job_result(self):
        """Remove a finished result and keep it absent after a catalog restart."""
        self.catalog.add_job("finished", {"source": None})
        self.catalog.update_job("finished", status="done", tracks=["track", "other"])
        self.catalog.delete_track("track")
        self.assertFalse(self.path.exists())
        self.assertEqual(self.catalog.snapshot()["tracks"], [])
        self.assertEqual(self.catalog.data["jobs"]["finished"]["tracks"], ["other"])
        restored = Catalog(self.outputs / "studio", self.outputs)
        self.assertEqual(restored.snapshot()["tracks"], [])
        with self.assertRaises(KeyError):
            restored.track("track")

    def test_active_sources_are_protected(self):
        """Reject both queued and running source jobs without changing their audio."""
        self.catalog.add_job("active", {"source": "track"})
        for status in ("queued", "running"):
            with self.subTest(status=status):
                self.catalog.update_job("active", status=status)
                with self.assertRaises(ValueError):
                    self.catalog.delete_track("track")
                self.assertTrue(self.path.is_file())
                self.assertEqual(self.catalog.track("track")["title"], "作品")
        self.catalog.update_job("active", status="canceled")
        self.catalog.delete_track("track")
        self.assertFalse(self.path.exists())

    def test_missing_audio_can_be_removed(self):
        """Allow cleaning a stale library entry even when its file is already gone."""
        self.path.unlink()
        self.catalog.delete_track("track")
        self.assertEqual(self.catalog.snapshot()["tracks"], [])
        with self.assertRaises(KeyError):
            self.catalog.delete_track("track")

    def test_other_tracks_and_shared_files_are_preserved(self):
        """Keep audio while another library entry refers to the same file."""
        self.catalog.add_track("other", self.path, "另一作品", {})
        self.catalog.update_track("track", {"archived": True})
        self.catalog.delete_track("track")
        self.assertTrue(self.path.is_file())
        self.assertEqual(self.catalog.track("other")["title"], "另一作品")
        self.catalog.delete_track("other")
        self.assertFalse(self.path.exists())

    def test_outside_paths_and_symlinks_are_protected(self):
        """Refuse to unlink files outside the outputs directory, including symlinks."""
        outside = self.root / "outside.wav"
        shutil.copyfile(self.path, outside)
        link = self.outputs / "link.wav"
        link.symlink_to(outside)
        for path in (outside, link):
            with self.subTest(path=path):
                self.catalog.data["tracks"]["track"]["path"] = str(path)
                with self.assertRaises(PermissionError):
                    self.catalog.delete_track("track")
                self.assertTrue(outside.is_file())

    def test_unlink_failure_keeps_the_record(self):
        """Leave the track usable when the filesystem refuses deletion."""
        with patch.object(Path, "unlink", side_effect=PermissionError("in use")):
            with self.assertRaises(PermissionError):
                self.catalog.delete_track("track")
        self.assertTrue(self.path.exists())
        self.assertEqual(self.catalog.track("track")["title"], "作品")
        self.assertEqual(self.catalog.data["deleted_paths"], [])

    def test_deleted_history_and_duplicate_audio_are_not_reimported(self):
        """Skip a deleted legacy path and identical historical copies on restart."""
        batch = self.outputs / "batch_old"
        batch.mkdir()
        original = batch / "original.wav"
        duplicate = batch / "duplicate.wav"
        shutil.copyfile(self.path, original)
        shutil.copyfile(self.path, duplicate)
        self.catalog.delete_track("track")
        restored = Catalog(self.outputs / "studio", self.outputs)
        self.assertEqual(restored.snapshot()["tracks"], [])
        self.assertTrue(original.exists())
        self.assertTrue(duplicate.exists())

    def test_deleted_source_cannot_be_queued(self):
        """Close the race between source lookup and job insertion."""
        self.catalog.delete_track("track")
        with self.assertRaises(KeyError):
            self.catalog.add_job("late", {"source": "track"})
        self.assertNotIn("late", self.catalog.data["jobs"])


if __name__ == "__main__":
    unittest.main()
