#!/usr/bin/env python3
"""Tests for how image-mcp sizes pictures and hands them back.

Run: python3 tests/test_image_delivery.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from image_server_stub import load_server  # noqa: E402


class Delivery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = load_server()

    def test_pictures_have_the_shape_of_a_letter_page(self):
        width, height = self.server._size("tall")
        self.assertAlmostEqual(width / height, 8.5 / 11, delta=0.005)
        self.assertEqual(self.server._size("wide"), (height, width))
        self.assertEqual(self.server._size(""), (width, height))
        self.assertEqual(self.server._size("panorama"), (width, height))
        for shape in self.server.SHAPES.values():
            self.assertEqual(shape[0] % 16, 0)
            self.assertEqual(shape[1] % 16, 0)
            self.assertLessEqual(shape[0] * shape[1], 1024 * 1024)

    def test_the_reply_is_text_then_every_picture(self):
        reply = self.server._deliver([b"a", b"b", b"c"])
        self.assertIsInstance(reply[0], str)
        self.assertIn("3 images", reply[0])
        self.assertEqual([image.data for image in reply[1:]], [b"a", b"b", b"c"])

    def test_a_caller_without_the_secret_draws_nothing(self):
        drawn = []
        self.server._generate = lambda *args, **kwargs: drawn.append(args) or []
        reply = self.server.generate_image("a red kite", ctx=None)
        self.assertEqual(reply, self.server.NOT_PROVEN)
        self.assertEqual(drawn, [])

    def test_pictures_travel_as_jpeg(self):
        # Four PNGs in one reply are over LibreChat's 5 MiB line limit.
        reply = self.server._deliver([b"a"])
        self.assertIn("This image", reply[0])
        self.assertEqual(reply[1].format, "jpeg")

    def test_a_seed_below_zero_is_random(self):
        self.assertEqual(self.server._random_seed(7), 7)
        for missing in (-1, "x", None):
            self.assertGreaterEqual(self.server._random_seed(missing), 0)

    def test_a_request_never_makes_more_than_the_set_number(self):
        usual_number = self.server.OPTIONS
        self.server.OPTIONS = 2
        try:
            self.assertEqual(self.server._picture_count(4), 2)
            self.assertEqual(self.server._picture_count(1), 1)
            self.assertEqual(self.server._picture_count(0), 1)
            self.assertEqual(self.server._picture_count("many"), 2)
        finally:
            self.server.OPTIONS = usual_number


class GpuSwapSetting(unittest.TestCase):
    def run_job(self, swap_is_on):
        """Run one job with a fake gpu_swap. -> (its result, the swap calls)."""
        server = load_server()
        swap_calls = []

        class FakeSwap:
            @staticmethod
            def unload(_url):
                swap_calls.append("unload")
                return [], True

            @staticmethod
            def restore(_url, _models):
                swap_calls.append("restore")
                return []

        server.GPU_SWAP = swap_is_on
        server.gpu_swap = FakeSwap
        return server._with_gpu(lambda: "a picture"), swap_calls

    def test_swap_off_leaves_ollama_alone(self):
        self.assertEqual(self.run_job(swap_is_on=False), ("a picture", []))

    def test_swap_on_always_looks_at_ollama_after_the_picture(self):
        self.assertEqual(self.run_job(swap_is_on=True), ("a picture", ["unload", "restore"]))


class Workflow(unittest.TestCase):
    def test_every_link_points_at_a_real_node(self):
        server = load_server()
        for workflow in (server._build_workflow("a cat", 880, 1136, 1, 4),
                         server._edit_workflow("a blue hat", "edits/x.png", 1, 2)):
            for key, node in workflow.items():
                for value in node["inputs"].values():
                    if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str):
                        self.assertIn(value[0], workflow, "node %s points at %s" % (key, value[0]))

    def test_the_model_and_its_text_encoder_match(self):
        # FLUX.2 dev with another model's encoder fails, or draws noise.
        server = load_server()
        workflow = server._build_workflow("a cat", 880, 1136, 1, 4)
        self.assertEqual(workflow["1"]["inputs"]["unet_name"], "flux2-dev-Q4_K_M.gguf")
        self.assertEqual(workflow["2"]["inputs"]["clip_name"], "mistral_3_small_flux2_fp4_mixed.safetensors")

    def test_a_model_can_do_without_lora_and_guidance(self):
        server = load_server()
        server.IMAGE_UNET = "other-model.safetensors"
        server.IMAGE_LORA = ""
        server.IMAGE_GUIDANCE = 0
        workflow = server._build_workflow("a cat", 880, 1136, 1, 4)
        self.assertEqual(workflow["1"]["class_type"], "UNETLoader")
        self.assertEqual(workflow["9"]["inputs"], {"model": ["1", 0], "conditioning": ["4", 0]})

    def test_flux2_dev_gets_its_loader_lora_and_guidance(self):
        server = load_server()
        draw = server._build_workflow("a cat", 880, 1136, 1, 4)
        edit = server._edit_workflow("a blue hat", "edits/x.png", 1, 2)
        for workflow, conditioning in ((draw, ["4", 0]), (edit, ["23", 0])):
            self.assertEqual(workflow["1"]["class_type"], "UnetLoaderGGUF")
            self.assertEqual(workflow["9"]["inputs"], {"model": ["30", 0], "conditioning": ["31", 0]})
            self.assertEqual(workflow["30"]["inputs"]["model"], ["1", 0])
            self.assertEqual(workflow["31"]["inputs"]["conditioning"], conditioning)


if __name__ == "__main__":
    unittest.main(verbosity=1)
