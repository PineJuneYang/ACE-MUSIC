"""Keep models on CUDA and reclaim idle weights for longer generation requests."""

import os
from contextlib import ExitStack, contextmanager

import soundfile
import torch
from loguru import logger

from acestep.core.generation.qwen_cuda_graph import estimate_qwen_decode_vram
from acestep.gpu_config import (
    estimate_dit_working_vram,
    get_dit_type_from_path,
    get_effective_free_vram_gb,
)


@contextmanager
def _park_weights(owner, model, device, on_demand_attr, label):
    """Keep the module available on demand and restore its original placement."""
    previous = getattr(owner, on_demand_attr, False)
    setattr(owner, on_demand_attr, True)
    try:
        model.to("cpu")
        torch.cuda.empty_cache()
        yield
    finally:
        try:
            model.to(device)
        except torch.cuda.OutOfMemoryError:
            model.to("cpu")
            torch.cuda.empty_cache()
            logger.warning("[VRAM] {} remains in RAM and will load on demand", label)
        else:
            setattr(owner, on_demand_attr, previous)


def _cuda_device(model):
    """Return the module's CUDA device if its weights are resident."""
    if model is not None:
        param = next(model.parameters(), None)
        if param is not None and param.device.type == "cuda":
            return param.device
    return None


def _requested_vram(dit_handler, request):
    """Estimate memory for the requested duration and DiT variant."""

    init_params = getattr(dit_handler, "last_init_params", None) or {}
    model_type = get_dit_type_from_path(init_params.get("config_path", ""))
    source = request.get("src_audio")
    duration = request.get("audio_duration") or 60.0
    if source and request.get("audio_duration") is None:
        try:
            duration = soundfile.info(source).duration
        except (OSError, RuntimeError, TypeError):
            pass  # The handler can resolve formats handled by other audio backends.
    return estimate_dit_working_vram(request.get("batch_size") or 1, duration, model_type)


@contextmanager
def make_room_for_planning(dit_handler, llm_handler, duration, batch_size, cfg_scale):
    """Reclaim the idle text encoder's VRAM if a long LM request needs it."""
    if (
        os.getenv("ACESTEP_GPU_FIRST") != "1"
        or not duration or duration <= 0
        or getattr(dit_handler, "offload_to_cpu", False)
        or getattr(llm_handler, "llm_backend", None) != "pt"
    ):
        yield
        return

    lm = getattr(llm_handler, "llm", None)
    text_encoder = getattr(dit_handler, "text_encoder", None)
    device = _cuda_device(text_encoder)
    if (
        device is None
        or device != _cuda_device(lm)
        or getattr(getattr(lm, "config", None), "model_type", None) != "qwen3"
    ):
        yield
        return

    # Audio codes arrive at 5 Hz. Include room for the prompt and metadata.
    sequences = batch_size * (2 if cfg_scale > 1 else 1)
    needed = estimate_qwen_decode_vram(lm, sequences, int(duration * 5) + 768)
    free = get_effective_free_vram_gb(device.index or 0)
    if free >= needed:
        yield
        return

    logger.info("[VRAM] Parking text encoder for 5Hz LM ({:.2f} GiB free, {:.2f} needed)", free, needed)
    with _park_weights(dit_handler, text_encoder, device, "_offload_text_encoder", "Text encoder"):
        yield


@contextmanager
def make_room_for_diffusion(dit_handler, llm_handler, request):
    """Reclaim LM VRAM first, followed by text encoder weights if needed."""
    if os.getenv("ACESTEP_GPU_FIRST") != "1" or getattr(dit_handler, "offload_to_cpu", False):
        yield
        return

    lm = None
    if getattr(llm_handler, "llm_backend", None) == "pt":
        if not getattr(llm_handler, "offload_to_cpu", False):
            lm = getattr(llm_handler, "llm", None)

    text_encoder = getattr(dit_handler, "text_encoder", None)
    lm_device = _cuda_device(lm)
    text_device = _cuda_device(text_encoder)
    device = lm_device or text_device
    if device is None:
        yield
        return

    needed = _requested_vram(dit_handler, request)
    free = get_effective_free_vram_gb(device.index or 0)
    with ExitStack() as parked:
        if lm_device is not None and free < needed:
            logger.info("[VRAM] Parking idle 5Hz LM in RAM ({:.2f} GiB free, {:.2f} needed)", free, needed)
            parked.enter_context(_park_weights(llm_handler, lm, lm_device, "offload_to_cpu", "5Hz LM"))
            free = get_effective_free_vram_gb(device.index or 0)
        if text_device == device and free < needed:
            logger.info("[VRAM] Loading text encoder on demand ({:.2f} GiB free, {:.2f} needed)", free, needed)
            parked.enter_context(_park_weights(
                dit_handler, text_encoder, text_device, "_offload_text_encoder", "Text encoder"
            ))
        yield
