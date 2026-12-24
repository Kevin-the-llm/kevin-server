#!/usr/bin/env python3
"""Tests for image-mcp/gpu_swap.py: the chat model always comes back, with
its own context length, fully on the GPU.

Run: python3 tests/test_image_gpu_swap.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "image-mcp"))
import gpu_swap  # noqa: E402

GB = 1 << 30


class FakeOllama:
    """Models in memory; a load lands partly on the CPU while `busy_gpu`."""

    def __init__(self, models, stuck=False, busy_gpu=0):
        self.models = {m["name"]: m for m in models}
        self.stuck, self.busy_gpu, self.calls = stuck, busy_gpu, []

    def __call__(self, base, path, body=None, timeout=10):
        self.calls.append((path, body))
        if path == "/api/ps":
            return {"models": [{"name": n, "context_length": m["ctx"], "size": m["size"],
                                "size_vram": m["size_vram"]} for n, m in self.models.items()]}
        if body.get("keep_alive") == 0:
            if not self.stuck:
                self.models.pop(body["model"], None)
            return {}
        size = 19 * GB
        on_gpu = size if self.busy_gpu <= 0 else size - 2 * GB
        self.busy_gpu -= 1
        self.models[body["model"]] = {"ctx": (body.get("options") or {}).get("num_ctx"),
                                      "size": size, "size_vram": on_gpu}
        return {}


def m26(**kw):
    return dict({"name": "gemma4:26b", "ctx": 65536, "size": 19 * GB, "size_vram": 19 * GB}, **kw)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class Swap(unittest.TestCase):
    def test_unload_then_restore_with_the_same_context(self):
        o = FakeOllama([m26()])
        before, free = gpu_swap.unload("u", o, sleep=lambda s: None)
        self.assertTrue(free)
        self.assertEqual(o.models, {})
        self.assertEqual(gpu_swap.restore("u", before, o, sleep=lambda s: None), [])
        load = [b for p, b in o.calls if p == "/api/generate" and b.get("keep_alive") == -1]
        self.assertEqual(load, [{"model": "gemma4:26b", "keep_alive": -1, "options": {"num_ctx": 65536}}])
        self.assertEqual(o.models["gemma4:26b"]["size_vram"], 19 * GB)

    def test_nothing_loaded_restores_nothing(self):
        o = FakeOllama([])
        before, free = gpu_swap.unload("u", o, sleep=lambda s: None)
        self.assertEqual((before, free), ([], True))
        self.assertEqual(gpu_swap.restore("u", before, o), [])

    def test_a_model_first_loaded_during_the_image_is_moved_to_the_gpu(self):
        """Another program had the card, so no model was loaded. A chat during
        the image then loaded one, mostly on the CPU (2026-12-24)."""
        o = FakeOllama([])
        before, _ = gpu_swap.unload("u", o, sleep=lambda s: None)
        o.models["gemma4:26b"] = m26(size_vram=2 * GB)
        self.assertEqual(gpu_swap.restore("u", before, o, sleep=lambda s: None), [])
        self.assertEqual(o.models["gemma4:26b"]["size_vram"], 19 * GB)
        self.assertEqual(o.models["gemma4:26b"]["ctx"], 65536)

    def test_a_busy_model_times_out_and_the_image_still_runs(self):
        o, c = FakeOllama([m26()], stuck=True), Clock()
        before, free = gpu_swap.unload("u", o, sleep=c.sleep, clock=c, wait=1.0)
        self.assertFalse(free)
        self.assertEqual([m["name"] for m in before], ["gemma4:26b"])   # still restored after

    def test_a_reload_that_lands_on_the_cpu_is_redone(self):
        """A chat request mid-image loads 26b partly on the CPU; keep_alive -1
        would keep it slow forever."""
        o = FakeOllama([m26()])
        before, _ = gpu_swap.unload("u", o, sleep=lambda s: None)
        o.busy_gpu = 1
        self.assertEqual(gpu_swap.restore("u", before, o, sleep=lambda s: None), [])
        self.assertEqual(o.models["gemma4:26b"]["size_vram"], 19 * GB)

    def test_the_same_weights_under_another_name_are_redone(self):
        """Home Assistant asks for gemma4:26b mid-image, and it lands on the
        CPU. Ollama then answers gemma4:26b-64k (the same weights) from that
        loaded copy, so the 64k name is not in its list at all."""
        class SharedWeights(FakeOllama):
            def __call__(self, base, path, body=None, timeout=10):
                loads = body and body.get("keep_alive") == -1
                if loads and "gemma4:26b" in self.models:
                    return {}
                return super().__call__(base, path, body, timeout)

        o = SharedWeights([m26(name="gemma4:26b-64k")])
        before, _ = gpu_swap.unload("u", o, sleep=lambda s: None)
        o.models["gemma4:26b"] = m26(size_vram=6 * GB)
        self.assertEqual(gpu_swap.restore("u", before, o, sleep=lambda s: None), [])
        self.assertEqual(list(o.models), ["gemma4:26b-64k"])
        self.assertEqual(o.models["gemma4:26b-64k"]["size_vram"], 19 * GB)

    def test_a_retry_brings_every_model_back(self):
        o = FakeOllama([m26(), m26(name="embedder", ctx=2048)])
        before, _ = gpu_swap.unload("u", o, sleep=lambda s: None)

        def second_load_lands_badly(base, path, body=None, timeout=10):
            loads = [b for p, b in o.calls if b and b.get("keep_alive") == -1]
            if body and body.get("keep_alive") == -1 and len(loads) == 1:
                o.busy_gpu = 1
            return o(base, path, body, timeout)

        self.assertEqual(gpu_swap.restore("u", before, second_load_lands_badly, sleep=lambda s: None), [])
        self.assertEqual(sorted(o.models), ["embedder", "gemma4:26b"])
        self.assertEqual(o.models["embedder"]["ctx"], 2048)
        for model in o.models.values():
            self.assertEqual(model["size_vram"], 19 * GB)

    def test_a_card_that_frees_late_is_waited_for(self):
        """ComfyUI gives the card back a moment after it says it has. One
        retry lost that race on 2026-11-14 and the chat model stayed at a
        quarter of its speed. Several patient retries win it."""
        o = FakeOllama([m26()])
        before, _ = gpu_swap.unload("u", o, sleep=lambda s: None)
        o.busy_gpu = 4                       # the first four loads land badly
        waits = []
        self.assertEqual(gpu_swap.restore("u", before, o, sleep=waits.append), [])
        self.assertEqual(o.models["gemma4:26b"]["size_vram"], 19 * GB)
        self.assertEqual([w for w in waits if w >= 1], [1, 2, 4, 8])   # longer each time

    def test_still_on_the_cpu_is_reported(self):
        o = FakeOllama([m26()])
        before, _ = gpu_swap.unload("u", o, sleep=lambda s: None)
        o.busy_gpu = 99                      # the card never comes free
        self.assertEqual(gpu_swap.restore("u", before, o, sleep=lambda s: None),
                         ["gemma4:26b still partly on the CPU"])
        loads = [b for p, b in o.calls if b and b.get("keep_alive") == -1]
        self.assertEqual(len(loads), 1 + gpu_swap.RELOAD_TRIES)   # and it stops

    def test_ollama_down_never_raises(self):
        def down(*a, **k):
            raise OSError("refused")
        self.assertEqual(gpu_swap.unload("u", down), ([], False))
        self.assertEqual(gpu_swap.restore("u", [m26()], down), ["gemma4:26b: OSError"])


if __name__ == "__main__":
    unittest.main()
