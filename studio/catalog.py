"""Persistent local tracks and generation jobs."""

import hashlib
import json
import threading
import time
from pathlib import Path

import numpy as np
import soundfile as sf


SAMPLES = [
    ("river-lights-240s.flac", "沿河的灯", "华语流行 · 钢琴", "river"),
    ("instrumental-480s.flac", "远山来信", "电影配乐 · 弦乐", "amber"),
    ("gui-thinking-60s.flac", "蓝调时刻", "Downtempo · Rhodes", "blue"),
    ("follow-up-45s.flac", "黄昏素描", "器乐 · 氛围", "rose"),
]
FORMATS = {".flac", ".wav", ".mp3", ".ogg"}


def inspect_audio(path: Path) -> tuple[float, list[float]]:
    """Measure duration and a compact waveform using bounded-size reads."""
    with sf.SoundFile(path) as audio:
        if not audio.frames:
            raise ValueError("音频为空")
        step = max(1, (audio.frames + 95) // 96)
        peaks = [float(np.max(np.abs(part))) for part in audio.blocks(
            blocksize=step, dtype="float32", always_2d=True
        )]
        scale = max(max(peaks), 0.01)
        return audio.frames / audio.samplerate, [round(v / scale, 3) for v in peaks]


class Catalog:
    """Serialize catalog updates and atomically replace the saved snapshot."""

    def __init__(self, directory: Path, outputs: Path):
        self.directory = directory
        self.outputs = outputs
        self.path = directory / "catalog.json"
        self.lock = threading.RLock()
        directory.mkdir(parents=True, exist_ok=True)
        self.data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {
            "tracks": {}, "jobs": {}, "samples_imported": False,
        }
        for job in self.data["jobs"].values():
            if job["status"] in {"queued", "running"}:
                job.update(status="failed", message="服务已重启，可以重新提交任务。")
        if not self.data["samples_imported"]:
            self.import_samples()
            self.data["samples_imported"] = True
        self.import_previous_tracks()
        self.save()

    def save(self):
        """Replace the persistent metadata only after the new file is complete."""
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.path)

    def import_samples(self):
        """Add the playable tracks produced during the local deployment tests."""
        for index, (filename, title, style, artwork) in reversed(list(enumerate(SAMPLES))):
            path = self.outputs / "smoke-test" / filename
            if path.is_file():
                self.add_track(f"sample-{index}", path, title, {"prompt": style}, artwork=artwork)

    def import_previous_tracks(self):
        """Make prior ACE-Step generations playable in the new workspace."""
        known = [Path(track["path"]) for track in self.data["tracks"].values()]
        seen = set(known)
        by_size = {}
        for path in known:
            if path.is_file():
                by_size.setdefault(path.stat().st_size, []).append(path)
        for path in sorted(self.outputs.glob("batch_*/*"), key=lambda item: item.stat().st_mtime):
            if path.suffix.lower() not in FORMATS or not path.is_file() or path.resolve() in seen:
                continue
            duplicates = by_size.get(path.stat().st_size, ())
            if any(self.digest(candidate) == self.digest(path) for candidate in duplicates):
                continue
            meta = {}
            if path.with_suffix(".json").is_file():
                try:
                    meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
            caption = str(meta.get("caption") or "")
            lyrics = str(meta.get("lyrics") or "")
            snippet = next((line.strip() for line in lyrics.splitlines()
                            if line.strip() and not line.lstrip().startswith(("[", "【"))), "")
            title = str(meta.get("title") or snippet or caption.split("，", 1)[0] or "历史作品")[:32]
            track_id = "legacy-" + hashlib.sha256(str(path.relative_to(self.outputs)).encode()).hexdigest()[:24]
            try:
                track = self.add_track(track_id, path, title, {
                    "mode": "create", "prompt": caption, "lyrics": lyrics,
                    "duration": meta.get("duration"), "bpm": meta.get("bpm"),
                    "seed": meta.get("seed"), "instrumental": bool(meta.get("instrumental")),
                    "language": meta.get("vocal_language"), "format": path.suffix[1:],
                }, created=path.stat().st_mtime)
            except (RuntimeError, ValueError):
                continue
            by_size.setdefault(path.stat().st_size, []).append(Path(track["path"]))

    @staticmethod
    def digest(path):
        """Check equal-size candidates without loading entire tracks into RAM."""
        with path.open("rb") as content:
            return hashlib.file_digest(content, "sha256").hexdigest()

    def add_track(self, track_id, path, title, options, *, artwork=None, parent=None, created=None):
        """Read audio metadata and publish a fully written track."""
        duration, peaks = inspect_audio(path)
        track = {
            "id": track_id, "title": title, "options": options, "favorite": False,
            "artwork": artwork or SAMPLES[sum(map(ord, track_id)) % len(SAMPLES)][3],
            "duration": duration, "peaks": peaks, "format": path.suffix[1:].upper(),
            "parent": parent, "created": created or time.time(), "archived": False,
            "path": str(path.resolve()),
        }
        with self.lock:
            self.data["tracks"][track_id] = track
            self.save()
        return track

    def track(self, track_id):
        """Look up a track by ID, including archived sources for existing jobs."""
        with self.lock:
            return dict(self.data["tracks"][track_id])

    def update_track(self, track_id, changes):
        """Persist library changes without touching the original audio."""
        with self.lock:
            self.data["tracks"][track_id].update(changes)
            self.save()

    def add_job(self, job_id, options):
        """Persist a new queued job and its reusable creation settings."""
        with self.lock:
            self.data["jobs"][job_id] = {
                "id": job_id, "options": options, "status": "queued", "progress": 0.0,
                "message": "排队中", "created": time.time(), "tracks": [],
            }
            self.save()

    def begin_job(self, job_id):
        """Claim a queued job unless it was canceled first."""
        with self.lock:
            if self.data["jobs"][job_id]["status"] != "queued":
                return False
            self.update_job(job_id, status="running", message="正在准备模型")
            return True

    def update_job(self, job_id, *, persist=True, **changes):
        """Update a job, leaving frequent progress updates in memory."""
        with self.lock:
            self.data["jobs"][job_id].update(changes)
            if persist:
                self.save()

    def cancel(self, job_id):
        """Cancel a queued job atomically before it is claimed by the worker."""
        with self.lock:
            if self.data["jobs"][job_id]["status"] != "queued":
                return False
            self.update_job(job_id, status="canceled", message="已取消")
            return True

    def snapshot(self):
        """Send public library details and recent jobs without filesystem paths."""
        with self.lock:
            tracks = [{k: v for k, v in t.items() if k != "path"}
                      for t in self.data["tracks"].values()]
            jobs = [job.copy() for job in self.data["jobs"].values()][-40:]
            return {"tracks": sorted(tracks, key=lambda t: -t["created"]), "jobs": list(reversed(jobs))}
