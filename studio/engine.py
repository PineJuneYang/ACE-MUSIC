"""Run Studio jobs on the existing ACE-Step CUDA inference pipeline."""

import os
import random
import shutil
import subprocess
from pathlib import Path

import soundfile as sf


class Engine:
    """Keep one model pair resident and run GPU jobs serially."""

    def __init__(self, project: Path):
        self.project = project
        self.dit = None
        self.lm = None
        self.status = "loading"
        self.error = ""
        self.fast = os.getenv("INIT_LM", "true").lower() == "false"

    def load(self):
        """Initialize the validated Turbo and 0.6B deployment profile."""
        from acestep.handler import AceStepHandler
        from acestep.llm_inference import LLMHandler

        self.status = "loading"
        dit, lm = AceStepHandler(), LLMHandler()
        status, ok = dit.initialize_service(
            project_root=str(self.project), config_path="acestep-v15-turbo", device="cuda",
            use_flash_attention=False, compile_model=False, offload_to_cpu=False,
            offload_dit_to_cpu=False, quantization="int8_weight_only", prefer_source="modelscope",
        )
        if not ok:
            raise RuntimeError(status)
        if not self.fast:
            status, ok = lm.initialize(
                checkpoint_dir=str(self.project / "checkpoints"), lm_model_path="acestep-5Hz-lm-0.6B",
                backend="pt", device="cuda", offload_to_cpu=False, dtype=None,
            )
            if not ok:
                raise RuntimeError(status)
        self.dit, self.lm = dit, lm
        self.status = "ready"
        self.error = ""

    def warmup(self):
        """Report a startup failure to the workspace instead of hiding it."""
        try:
            self.load()
        except Exception as exc:
            self.status, self.error = "failed", str(exc)

    def generate(self, options, source, folder, publish, progress):
        """Create reproducible single-batch versions without exceeding the GPU preset."""
        from acestep.inference import GenerationConfig, GenerationParams, create_sample, generate_music

        if self.status != "ready":
            raise RuntimeError(self.error or "ACE-Step 模型尚未就绪")
        folder.mkdir(parents=True, exist_ok=True)
        mode = options["mode"]
        caption, lyrics = options["prompt"], options["lyrics"]
        bpm, language = options["bpm"], options["language"]
        instrumental = options["instrumental"]
        if instrumental:
            lyrics = "[Instrumental]"
        if mode == "create" and options["write_lyrics"] and not lyrics:
            progress(0.06, "正在写歌词")
            sample = create_sample(self.lm, caption, vocal_language=language)
            if not sample.success:
                raise RuntimeError(sample.error)
            caption, lyrics = sample.caption or caption, sample.lyrics
            bpm = bpm or sample.bpm
            language = sample.language or language
        audio_path = source["path"] if source else None
        if mode == "trim":
            output = folder / "trim.flac"
            self.trim(audio_path, output, options["start"], options["end"])
            publish(output, options)
            return

        start, end = options["start"], options["end"]
        if mode == "extend":
            start, end = source["duration"], source["duration"] + options["extension"]
        task = {"remix": "cover", "replace": "repaint", "extend": "repaint"}.get(mode, "text2music")
        thinking = options["thinking"] and not self.fast and mode == "create"
        base_seed = options["seed"] if options["seed"] >= 0 else random.randrange(2**32)
        versions = options["versions"]
        for index in range(versions):
            seed = (base_seed + index) % (2**32)
            params = GenerationParams(
                task_type=task, caption=caption, lyrics=lyrics, duration=options["duration"],
                instrumental=instrumental, thinking=thinking, bpm=bpm, vocal_language=language,
                use_cot_caption=False, use_cot_metas=thinking, use_cot_language=thinking,
                src_audio=audio_path if task != "text2music" else None,
                reference_audio=audio_path if mode == "reference" else None,
                repainting_start=start, repainting_end=end,
                chunk_mask_mode="explicit" if task == "repaint" else "auto",
                repaint_wav_crossfade_sec=0.08, audio_cover_strength=options["strength"],
                enable_normalization=task != "repaint", inference_steps=8, shift=3.0,
            )

            def update(value, desc="", **_):
                stage = "正在编排" if value < 0.5 else "正在生成" if value < 0.8 else "正在解码音频"
                progress((index + float(value)) / versions, stage)

            progress((index + 0.1) / versions, "正在编排" if thinking else "正在生成")
            result = generate_music(
                self.dit, self.lm, params,
                GenerationConfig(batch_size=1, audio_format=options["format"], use_random_seed=False, seeds=[seed]),
                save_dir=str(folder), progress=update,
            )
            if not result.success or not result.audios or not result.audios[0].get("path"):
                raise RuntimeError(result.error or "生成未返回可用的音频")
            publish(Path(result.audios[0]["path"]), {**options, "lyrics": lyrics, "seed": seed})

    @staticmethod
    def trim(source, output, start, end):
        """Export a selected time range as 24-bit, 48 kHz FLAC."""
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("找不到 FFmpeg")
        subprocess.run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-ss", str(start), "-i", str(source), "-t", str(end - start),
            "-ar", "48000", "-ac", "2", "-sample_fmt", "s32", str(output),
        ], check=True, capture_output=True, timeout=120)
        sf.info(output)
