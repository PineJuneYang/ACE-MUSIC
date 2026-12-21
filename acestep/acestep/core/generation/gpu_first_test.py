"""Tests for the CUDA-resident generation policy under memory pressure."""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import torch

from acestep.core.generation.gpu_first import make_room_for_diffusion, make_room_for_planning


class GpuFirstTests(unittest.TestCase):
    """Exercise resident and temporary offload behavior without CUDA."""

    def setUp(self):
        self.model = Mock()
        self.device = torch.device("cuda:0")
        self.model.parameters.side_effect = lambda: iter([SimpleNamespace(device=self.device)])
        self.lm = SimpleNamespace(llm=self.model, llm_backend="pt", offload_to_cpu=False)
        self.dit = SimpleNamespace(last_init_params={"config_path": "acestep-v15-turbo"})
        self.request = {"batch_size": 1, "audio_duration": 180}
        enabled = patch.dict(os.environ, {"ACESTEP_GPU_FIRST": "1"})
        enabled.start()
        self.addCleanup(enabled.stop)

    @patch("acestep.core.generation.gpu_first.get_effective_free_vram_gb", return_value=2.0)
    def test_keeps_model_resident_with_headroom(self, _free):
        """Leave both models on CUDA while sufficient VRAM remains."""
        with make_room_for_diffusion(self.dit, self.lm, self.request):
            self.model.to.assert_not_called()
        self.model.to.assert_not_called()

    @patch("torch.cuda.empty_cache")
    @patch("acestep.core.generation.gpu_first.get_effective_free_vram_gb", return_value=1.1)
    def test_restores_lm_even_when_generation_fails(self, _free, _cache):
        """Restore the GPU-resident model after a failed DiT request."""
        with self.assertRaises(ValueError):
            with make_room_for_diffusion(self.dit, self.lm, self.request):
                self.model.to.assert_called_once_with("cpu")
                raise ValueError("generation failed")
        self.assertEqual(self.model.to.call_args_list, [call("cpu"), call(self.device)])
        self.assertFalse(self.lm.offload_to_cpu)

    @patch("torch.cuda.empty_cache")
    @patch("acestep.core.generation.gpu_first.get_effective_free_vram_gb", return_value=1.1)
    def test_loads_on_demand_if_cuda_fills_during_generation(self, _free, _cache):
        """Preserve the generation outcome if returning the LM to CUDA runs out of space."""
        self.model.to.side_effect = [None, torch.cuda.OutOfMemoryError(), None]
        with make_room_for_diffusion(self.dit, self.lm, self.request):
            pass
        self.assertEqual(self.model.to.call_args_list, [call("cpu"), call(self.device), call("cpu")])
        self.assertTrue(self.lm.offload_to_cpu)

    def test_leaves_existing_offload_mode_alone(self):
        """Defer to the standard offload path when it is already active."""
        self.lm.offload_to_cpu = True
        with make_room_for_diffusion(self.dit, self.lm, self.request):
            pass
        self.model.to.assert_not_called()

    @patch("torch.cuda.empty_cache")
    @patch("acestep.core.generation.gpu_first.get_effective_free_vram_gb", side_effect=[0.9, 2.1])
    def test_long_diffusion_parks_text_after_lm(self, _free, _cache):
        """The text encoder is only parked when releasing the LM is insufficient."""
        encoder = Mock()
        encoder.parameters.side_effect = lambda: iter([SimpleNamespace(device=self.device)])
        self.dit.text_encoder = encoder
        self.request["audio_duration"] = 480
        with make_room_for_diffusion(self.dit, self.lm, self.request):
            self.model.to.assert_called_once_with("cpu")
            encoder.to.assert_called_once_with("cpu")
            self.assertTrue(self.dit._offload_text_encoder)
        self.assertFalse(self.dit._offload_text_encoder)
        encoder.to.assert_called_with(self.device)

    @patch("torch.cuda.empty_cache")
    @patch("acestep.core.generation.gpu_first.estimate_qwen_decode_vram", return_value=1.3)
    @patch("acestep.core.generation.gpu_first.get_effective_free_vram_gb", return_value=0.9)
    def test_long_planning_frees_encoder_vram(self, _free, estimate, _cache):
        """Keep the LM on CUDA and move the unused text encoder only for planning."""
        encoder = Mock()
        encoder.parameters.side_effect = lambda: iter([SimpleNamespace(device=self.device)])
        self.dit.text_encoder = encoder
        self.model.config.model_type = "qwen3"
        with make_room_for_planning(self.dit, self.lm, 480, 1, 2.0):
            encoder.to.assert_called_once_with("cpu")
            self.model.to.assert_not_called()
        estimate.assert_called_once_with(self.model, 2, 3168)
        encoder.to.assert_called_with(self.device)
