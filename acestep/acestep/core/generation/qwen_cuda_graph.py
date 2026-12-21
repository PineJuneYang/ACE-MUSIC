"""CUDA graph replay for single-token Qwen3 decoding with a fixed-size KV cache."""

import os

import torch
from loguru import logger
from transformers import StaticCache

from acestep.gpu_config import get_effective_free_vram_gb


def estimate_qwen_decode_vram(model, batch_size, tokens):
    """Return KV-cache and CUDA graph working space in GiB."""
    config = model.config
    cache_bytes = (
        2 * batch_size * config.num_hidden_layers * config.num_key_value_heads
        * config.head_dim * tokens * next(model.parameters()).element_size()
    )
    return cache_bytes / 1024**3 + 0.5


class QwenCudaGraph:
    """Keep the model forward on a CUDA graph while the caller samples tokens."""

    def __init__(self, model, input_ids, attention_mask, max_new_tokens):
        device = input_ids.device
        batch_size, prompt_length = input_ids.shape
        cache_length = ((prompt_length + max_new_tokens + 7) // 8) * 8
        cache = StaticCache(config=model.config, max_cache_len=cache_length)
        self.token = input_ids[:, -1:].contiguous().clone()
        self.position = torch.full((1,), prompt_length, device=device, dtype=torch.long)
        self.mask = torch.zeros((batch_size, 1, 1, cache_length), device=device, dtype=torch.bool)
        self.mask[:, 0, 0, :prompt_length] = attention_mask.bool()
        self.mask[:, 0, 0, prompt_length] = True
        self.first_logits = model(
            input_ids=input_ids,
            attention_mask=attention_mask,
            past_key_values=cache,
            use_cache=True,
            logits_to_keep=1,
        ).logits[:, -1, :]

        inputs = dict(
            input_ids=self.token,
            attention_mask={"full_attention": self.mask},
            cache_position=self.position,
            past_key_values=cache,
            use_cache=True,
            logits_to_keep=1,
        )
        # Keep the cache tensors alive for the lifetime of the captured graph.
        self.cache = cache
        self.graph = torch.cuda.CUDAGraph()
        capture_stream = torch.cuda.Stream(device=device)
        capture_stream.wait_stream(torch.cuda.current_stream(device))
        with torch.cuda.stream(capture_stream):
            model(**inputs)
        torch.cuda.current_stream(device).wait_stream(capture_stream)
        with torch.cuda.graph(self.graph, stream=capture_stream):
            self.step_logits = model(**inputs).logits[:, -1, :]

    def logits(self, generated_ids, step):
        """Return the next logits from prompt prefill or single-token replay."""
        if step == 0:
            return self.first_logits
        position = generated_ids.shape[1] - 1
        self.token.copy_(generated_ids[:, -1:])
        self.position.fill_(position)
        self.mask[:, 0, 0, position] = True
        self.graph.replay()
        return self.step_logits


def try_qwen_cuda_graph(model, input_ids, attention_mask, max_new_tokens):
    """Enable replay only for compatible long requests with CUDA memory headroom."""
    config = getattr(model, "config", None)
    if (
        os.getenv("ACESTEP_LM_CUDA_GRAPH") != "1"
        or input_ids.device.type != "cuda"
        or input_ids.shape[0] != 2
        or max_new_tokens < 128
        or attention_mask is None
        or getattr(config, "model_type", None) != "qwen3"
        or getattr(config, "_attn_implementation", None) != "sdpa"
        or set(getattr(config, "layer_types", ())) != {"full_attention"}
    ):
        return None

    free = get_effective_free_vram_gb(input_ids.device.index or 0)
    needed = estimate_qwen_decode_vram(model, input_ids.shape[0], input_ids.shape[1] + max_new_tokens + 7)
    if free < needed:
        return None

    try:
        decoder = QwenCudaGraph(model, input_ids, attention_mask, max_new_tokens)
    except RuntimeError as exc:
        logger.warning("[5Hz LM] CUDA graph unavailable, using eager decoding: {}", exc)
    else:
        logger.info("[5Hz LM] Replaying Qwen3 decode on CUDA")
        return decoder
    torch.cuda.empty_cache()
    return None
