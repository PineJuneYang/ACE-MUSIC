"""Serve the local music workspace and its persistent generation queue."""

import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import uuid4

import uvicorn
from fastapi import FastAPI, HTTPException, Request as HttpRequest, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from studio.catalog import Catalog, inspect_audio
from studio.engine import Engine


ROOT = Path(__file__).resolve().parents[1]
WEB = Path(__file__).with_name("web")
OUTPUTS = ROOT / "acestep" / "gradio_outputs"
DATA = OUTPUTS / "studio"
LOG = logging.getLogger(__name__)


class Request(BaseModel):
    """The settings stored with each creation and reusable from the library."""

    title: str = Field(default="", max_length=100)
    prompt: str = Field(default="", max_length=1200)
    lyrics: str = Field(default="", max_length=4096)
    mode: Literal["create", "reference", "remix", "replace", "extend", "trim"] = "create"
    duration: float = Field(default=120, ge=10, le=480, allow_inf_nan=False)
    versions: int = Field(default=1, ge=1, le=2)
    instrumental: bool = False
    write_lyrics: bool = False
    thinking: bool = True
    language: Literal["unknown", "zh", "en", "ja", "ko", "es", "fr", "de"] = "unknown"
    bpm: int | None = Field(default=None, ge=30, le=300)
    format: Literal["flac", "wav32", "mp3"] = "flac"
    seed: int = Field(default=-1, ge=-1, lt=2**32)
    source: str | None = None
    start: float = Field(default=0, ge=0, allow_inf_nan=False)
    end: float = Field(default=0, ge=0, allow_inf_nan=False)
    extension: float = Field(default=30, ge=10, le=120, allow_inf_nan=False)
    strength: float = Field(default=0.7, ge=0, le=1, allow_inf_nan=False)


class TrackChanges(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=100)
    favorite: bool | None = None
    archived: bool | None = None


def create_app() -> FastAPI:
    """Build one loopback workspace with one serial GPU worker."""
    catalog = Catalog(DATA, OUTPUTS)
    engine = Engine(ROOT / "acestep")
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ace-step")

    @asynccontextmanager
    async def lifespan(_):
        worker.submit(engine.warmup)
        yield
        worker.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(title="泛音 Studio", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    app.mount("/assets", StaticFiles(directory=WEB), name="studio_assets")

    @app.middleware("http")
    async def keep_local_writes(request: HttpRequest, call_next):
        """Accept browser write requests only from the current loopback workspace."""
        origin = request.headers.get("origin")
        if request.method in {"POST", "PATCH", "DELETE"} and origin:
            if origin != f"{request.url.scheme}://{request.url.netloc}":
                return JSONResponse({"detail": "请在本地工作台中操作"}, status_code=403)
        return await call_next(request)

    def get_track(track_id):
        try:
            item = catalog.track(track_id)
        except KeyError as exc:
            raise HTTPException(404, "找不到这首作品") from exc
        path = Path(item["path"]).resolve()
        if not path.is_relative_to(OUTPUTS.resolve()) or not path.is_file():
            raise HTTPException(404, "音频文件已移动或不可用")
        item["path"] = str(path)
        return item

    def run_job(job_id, options, source):
        if not catalog.begin_job(job_id):
            return
        ids = []
        def publish(path, settings):
            track_id = uuid4().hex
            suffix = f" · 版本 {len(ids) + 1}" if options["versions"] > 1 else ""
            catalog.add_track(track_id, path, options["title"] + suffix, settings, parent=options["source"])
            ids.append(track_id)
            catalog.update_job(job_id, tracks=ids.copy())

        def progress(value, label):
            catalog.update_job(job_id, progress=min(0.99, max(0, value)), message=label, persist=False)

        try:
            engine.generate(options, source, DATA / "tracks" / job_id, publish, progress)
        except Exception as exc:
            LOG.exception("Studio generation job failed")
            catalog.update_job(job_id, status="failed", message=str(exc).split("\n\n")[0][:400])
        else:
            catalog.update_job(job_id, status="done", message="已保存到作品库", progress=1)

    @app.get("/")
    def home():
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/api/state")
    def state():
        return {**catalog.snapshot(), "engine": {"status": engine.status, "error": engine.error[:400],
                                                  "lyrics": not engine.fast}}

    @app.post("/api/jobs", status_code=202)
    def create_job(request: Request):
        options = request.model_dump()
        options["prompt"] = request.prompt.strip()
        options["lyrics"] = request.lyrics.strip()
        source = get_track(request.source) if request.source else None
        if request.mode != "create" and source is None:
            raise HTTPException(422, "请先上传音频或从作品库选择源曲目")
        if request.mode not in {"extend", "trim"} and not (options["prompt"] or options["lyrics"]):
            raise HTTPException(422, "请输入音乐描述或歌词")
        if request.mode in {"trim", "replace"} and not 0 <= request.start < request.end <= source["duration"] + 0.001:
            raise HTTPException(422, "片段的起止时间必须在曲目范围内")
        if request.mode == "extend" and source["duration"] + request.extension > 480:
            raise HTTPException(422, "续写后的曲目最长 480 秒")
        if request.write_lyrics and engine.fast:
            raise HTTPException(422, "快速启动模式下请手动输入歌词")
        options["title"] = request.title.strip() or (source["title"] if source else "未命名作品")
        if request.mode == "trim":
            options["versions"] = 1
        job_id = uuid4().hex
        try:
            catalog.add_job(job_id, options)
        except KeyError as exc:
            raise HTTPException(404, "源音频已删除，请重新选择") from exc
        worker.submit(run_job, job_id, options, source)
        return {"id": job_id}

    @app.delete("/api/jobs/{job_id}")
    def cancel_job(job_id: str):
        try:
            canceled = catalog.cancel(job_id)
        except KeyError as exc:
            raise HTTPException(404, "找不到该任务") from exc
        if not canceled:
            raise HTTPException(409, "当前任务已开始生成")
        return {"ok": True}

    @app.patch("/api/tracks/{track_id}")
    def update_track(track_id: str, changes: TrackChanges):
        get_track(track_id)
        update = changes.model_dump(exclude_none=True)
        if "title" in update:
            update["title"] = update["title"].strip()
            if not update["title"]:
                raise HTTPException(422, "作品名不能为空")
        catalog.update_track(track_id, update)
        return {"ok": True}

    @app.get("/api/audio/{track_id}")
    def audio(track_id: str, download: bool = False):
        track = get_track(track_id)
        path = Path(track["path"])
        filename = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", track["title"]) + path.suffix
        return FileResponse(path, filename=filename, content_disposition_type="attachment" if download else "inline")

    @app.delete("/api/tracks/{track_id}")
    def delete_track(track_id: str):
        """Remove a library entry and its audio while protecting active source jobs."""
        try:
            catalog.delete_track(track_id)
        except KeyError as exc:
            raise HTTPException(404, "找不到这首作品") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(403, "无法删除音频，请检查文件位置、权限或占用情况") from exc
        except OSError as exc:
            LOG.exception("Studio track deletion failed")
            raise HTTPException(500, "无法删除音频文件，请稍后重试") from exc
        return {"ok": True}

    @app.post("/api/uploads", status_code=201)
    def upload(file: UploadFile):
        name = Path(file.filename or "导入音频")
        if name.suffix.lower() not in {".flac", ".wav", ".mp3", ".ogg"}:
            raise HTTPException(422, "请上传 WAV、FLAC、MP3 或 OGG 文件")
        track_id = uuid4().hex
        folder = DATA / "uploads"
        folder.mkdir(exist_ok=True)
        destination = folder / (track_id + name.suffix.lower())
        try:
            size = 0
            with destination.open("xb") as output:
                while chunk := file.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > 180 * 1024**2:
                        raise HTTPException(413, "音频超过 180 MB")
                    output.write(chunk)
            duration, _ = inspect_audio(destination)
            if not 1 <= duration <= 480:
                raise HTTPException(422, "音频长度应在 1 到 480 秒之间")
            catalog.add_track(track_id, destination, name.stem[:100], {"mode": "upload"})
        except (RuntimeError, ValueError) as exc:
            destination.unlink(missing_ok=True)
            raise HTTPException(422, "无法读取音频文件") from exc
        except Exception:
            destination.unlink(missing_ok=True)
            raise
        return {"id": track_id}

    return app


if __name__ == "__main__":
    uvicorn.run(create_app(), host="127.0.0.1", port=int(os.getenv("ACESTEP_STUDIO_PORT", "7860")))
