"""Validate graph-decoded logits against eager Qwen3 on a small CUDA model."""

import unittest

import torch
from transformers import Qwen3Config, Qwen3ForCausalLM

from acestep.core.generation.qwen_cuda_graph import QwenCudaGraph


@unittest.skipUnless(torch.cuda.is_available(), "CUDA is required for graph replay")
class QwenCudaGraphTests(unittest.TestCase):
    """Cover prefill and replay with different prompt lengths in the CFG branches."""

    @torch.inference_mode()
    def test_left_padded_logits_match_eager(self):
        """Replay with a growing attention mask and match the eager last-token logits."""
        config = Qwen3Config(
            vocab_size=64, hidden_size=32, intermediate_size=64, num_hidden_layers=2,
            num_attention_heads=4, num_key_value_heads=2, head_dim=8,
        )
        config._attn_implementation = "sdpa"
        model = Qwen3ForCausalLM(config).cuda().eval()
        ids = torch.tensor([[1, 2, 3, 4], [0, 0, 3, 4]], device="cuda")
        mask = ids.ne(0).long()
        decoder = QwenCudaGraph(model, ids, mask, max_new_tokens=8)
        for step in range(4):
            expected = model(input_ids=ids, attention_mask=mask, logits_to_keep=1).logits[:, -1, :]
            torch.testing.assert_close(decoder.logits(ids, step), expected, rtol=1e-4, atol=1e-5)
            ids = torch.cat((ids, torch.full_like(ids[:, :1], step + 5)), dim=1)
            mask = torch.cat((mask, torch.ones_like(mask[:, :1])), dim=1)
