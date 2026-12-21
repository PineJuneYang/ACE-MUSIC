"""Check custom duration validation and forwarding without loading the models."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from studio.engine import Engine
from studio.server import Request, create_app


class DurationTests(unittest.TestCase):
    """Preserve fractional seconds from requests through the generation boundary."""

    def test_custom_duration(self):
        """Accept arbitrary whole seconds and fractional seconds within the range."""
        for duration in (10, 45, 90, 120.5, 479.9, 480):
            with self.subTest(duration=duration):
                self.assertEqual(Request(duration=duration).duration, duration)

    def test_invalid_duration(self):
        """Reject out-of-range and non-finite durations."""
        for duration in (0, 9.9, 480.1, float("nan"), float("inf"), "bad"):
            with self.subTest(duration=duration), self.assertRaises(ValidationError):
                Request(duration=duration)

    def test_defaults(self):
        """Keep the default length and version count unchanged."""
        request = Request()
        self.assertEqual(request.duration, 120)
        self.assertEqual(request.versions, 1)

    def test_job_keeps_fractional_duration(self):
        """Persist and queue a custom duration without rounding it."""
        with patch("studio.server.Catalog") as catalog, \
                patch("studio.server.Engine"), \
                patch("studio.server.ThreadPoolExecutor") as executor:
            app = create_app()
            with TestClient(app, base_url="http://127.0.0.1") as client:
                response = client.post("/api/jobs", json={
                    "prompt": "Piano", "duration": 120.5,
                })
            self.assertEqual(response.status_code, 202)
            self.assertEqual(catalog.return_value.add_job.call_args.args[1]["duration"], 120.5)
            self.assertEqual(executor.return_value.submit.call_args.args[2]["duration"], 120.5)

    def test_generation_keeps_fractional_duration(self):
        """Forward the requested length to ACE-Step in both planning modes."""
        inference = MagicMock()
        inference.GenerationParams.side_effect = lambda **kwargs: SimpleNamespace(**kwargs)
        inference.generate_music.return_value = SimpleNamespace(
            success=True, audios=[{"path": "test.flac"}],
        )
        engine = Engine(Path("acestep"))
        engine.status = "ready"
        engine.fast = False
        with patch.dict("sys.modules", {"acestep.inference": inference}), \
                TemporaryDirectory() as directory:
            for thinking in (True, False):
                with self.subTest(thinking=thinking):
                    options = Request(
                        prompt="Piano", duration=120.5, thinking=thinking,
                    ).model_dump()
                    engine.generate(options, None, Path(directory), MagicMock(), MagicMock())
                    params = inference.generate_music.call_args.args[2]
                    self.assertEqual(params.duration, 120.5)
                    self.assertEqual(params.thinking, thinking)


if __name__ == "__main__":
    unittest.main()
