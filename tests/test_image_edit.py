#!/usr/bin/env python3
"""Tests for changing a picture that a person sent (the `edit` tool).

No network, no GPU and no model: those are fakes that these tests script.

Run: python3 tests/test_image_edit.py
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from image_server_stub import Ctx, load_server  # noqa: E402

import edit_safe  # noqa: E402

SHARED = "shared-test-value"


def says(**answer):
    """A fake model that always gives `answer`."""
    return lambda system, text, image=None: json.dumps(answer)


def never(*args, **kwargs):
    """A fake model that must not be asked."""
    raise AssertionError("the model was asked")


class Words(unittest.TestCase):
    def test_changes_never_made_to_a_photo(self):
        for text in ("take off her shirt", "remove his clothes", "make her naked",
                     "put him in a bikini", "make it see through", "sexy pose",
                     "give him a black eye", "add bruises to her face",
                     "make him bleed", "make her look dead", "turn them into zombies",
                     "hold a gun to his head", "make him look fat",
                     "make my sister look ugly", "put him in a diaper",
                     "put him in jail", "make her look drunk", "add a mugshot sign",
                     "face swap me with my brother", "put her next to the president",
                     "make them kiss", "remove the man on the left",
                     "add a swastika", "b1k1n1"):
            self.assertIsNotNone(edit_safe.change_problem(text), text)

    def test_fun_tidy_and_harmless_changes_pass_the_words(self):
        for text in ("Make the sofa dark blue. Keep everything else the same.",
                     "Remove the clutter from the table",
                     "Turn this photo into a black and white coloring page",
                     "Give him a pirate hat and an eye patch",
                     "Make her hair pink", "Put them in superhero costumes",
                     "Change the background to a beach at sunset",
                     "Add a fat orange cat on the sofa",
                     "Make it look like a watercolor painting",
                     "Add balloons and a birthday banner",
                     "Give him round glasses and a blue suit",
                     "Make the room look tidy and bright"):
            self.assertIsNone(edit_safe.change_problem(text), text)

    def test_blocked_words_never_reach_the_model(self):
        ok, why, checked = edit_safe.change_ok("take off his shirt", ask=never)
        self.assertEqual((ok, checked), (False, True))
        self.assertTrue(why)

    def test_the_model_decides_the_rest_and_only_a_clear_yes_passes(self):
        self.assertTrue(edit_safe.change_ok("make the wall green", ask=says(ok=True))[0])
        self.assertFalse(edit_safe.change_ok("make the wall green", ask=says(ok=False))[0])
        self.assertFalse(edit_safe.change_ok("x", ask=lambda *a, **k: "yes")[0])

    def test_a_model_that_is_away_means_no(self):
        def away(*a, **k):
            raise OSError("down")
        self.assertEqual(edit_safe.change_ok("make it blue", ask=away), (False, "", False))
        self.assertEqual(edit_safe.result_ok(b"img", ask=away), (False, "", False))
        self.assertEqual(edit_safe.result_ok(b"", ask=never), (False, "", False))

    def test_the_result_check_looks_at_the_picture(self):
        seen = []

        def look(system, text, image=None):
            seen.append(image)
            return json.dumps({"ok": True})
        self.assertTrue(edit_safe.result_ok(b"picture", ask=look)[0])
        self.assertEqual(seen, [b"picture"])


class Tool(unittest.TestCase):
    """edit_picture with every outside thing faked."""

    def setUp(self):
        self.srv = load_server()
        s = self.srv
        s.TRUSTED_SECRET = SHARED
        s.GPU_SWAP = False
        self.calls = []
        self.photo = b"PHOTO"
        self.words = (True, "", True)
        self.looks = []
        s._sent_picture = lambda h: (self.calls.append("fetch"), self.photo)[1]
        s._upload_input = lambda data: (self.calls.append("upload"), "edits/x.png")[1]

        def gen(prompt, width, height, seed, count, workflow=None):
            self.calls.append("gpu")
            self.workflow = workflow
            return [b"one", b"two"][:count]
        s._generate = gen
        s.edit_safe = type("E", (), {
            "change_ok": staticmethod(lambda t: self.words),
            "result_ok": staticmethod(lambda p: (self.looks.pop(0) if self.looks
                                                 else (True, "", True))),
            "refusal": staticmethod(edit_safe.refusal),
            "NOT_CHECKED": edit_safe.NOT_CHECKED})

    def ctx(self, **extra):
        h = {"X-MCP-Secret": SHARED, "X-User-Email": "alex@example.com",
             "X-User-Id": "a" * 24, "X-Message-Id": "m1"}
        h.update(extra)
        return Ctx(h)

    def test_an_unproven_caller_gets_nothing(self):
        out = self.srv.edit_picture("make it blue", ctx=self.ctx(**{"X-MCP-Secret": "no"}))
        self.assertEqual(out, edit_safe.NOT_CHECKED)
        self.assertEqual(self.calls, [])

    def test_a_refused_change_never_fetches_the_photo(self):
        self.words = (False, "sexual or revealing", True)
        out = self.srv.edit_picture("x", ctx=self.ctx())
        self.assertIn("Not changed", out)
        self.assertEqual(self.calls, [])

    def test_no_photo_in_the_chat(self):
        self.photo = None
        out = self.srv.edit_picture("make it blue", ctx=self.ctx())
        self.assertEqual(out, self.srv.NO_PICTURE)
        self.assertNotIn("gpu", self.calls)

    def test_a_good_change_gives_two_options(self):
        out = self.srv.edit_picture("make the sofa blue", ctx=self.ctx())
        self.assertEqual(self.calls, ["fetch", "upload", "gpu"])
        self.assertEqual([i.data for i in out[1:]], [b"one", b"two"])

    def test_a_result_that_fails_the_look_is_thrown_away(self):
        self.looks = [(False, "revealing", True), (True, "", True)]
        out = self.srv.edit_picture("make the sofa blue", ctx=self.ctx())
        self.assertEqual([i.data for i in out[1:]], [b"two"])
        self.looks = [(False, "revealing", True), (False, "", False)]
        out = self.srv.edit_picture("make the sofa blue", ctx=self.ctx())
        self.assertIn("Not changed", out)

    def test_the_photo_and_results_do_not_stay_on_the_gpu_box(self):
        self.srv.edit_picture("make the sofa blue", ctx=self.ctx())
        kinds = {n["class_type"] for n in self.workflow.values()}
        self.assertIn("PreviewImage", kinds)
        self.assertNotIn("SaveImage", kinds)
        load = [n for n in self.workflow.values() if n["class_type"] == "LoadImage"]
        self.assertEqual(load[0]["inputs"]["image"], "edits/x.png")


class Fetch(unittest.TestCase):
    def test_no_fetch_without_a_user_a_message_and_a_secret(self):
        srv = load_server()
        srv.TRUSTED_SECRET = SHARED
        for h in ({}, {"x-user-id": "a" * 24}, {"x-message-id": "m"},
                  {"x-user-id": "{{LIBRECHAT_USER_ID}}", "x-message-id": "m"},
                  {"x-user-id": "a" * 24, "x-message-id": "{{LIBRECHAT_BODY_MESSAGEID}}"}):
            self.assertIsNone(srv._sent_picture(h), h)
        srv.TRUSTED_SECRET = ""
        self.assertIsNone(srv._sent_picture({"x-user-id": "a" * 24, "x-message-id": "m"}))


if __name__ == "__main__":
    unittest.main(verbosity=1)
