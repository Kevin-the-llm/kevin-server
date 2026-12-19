#!/usr/bin/env python3
"""Tests for the small model's rewrite (errand-runner/quick_rewrite.py).
No network: the model is stood in.

Run: python3 tests/test_errand_quick_rewrite.py
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))

import quick_rewrite  # noqa: E402


class Rewrite(unittest.TestCase):
    def setUp(self):
        self._old = (quick_rewrite.MODEL, quick_rewrite.ask_model)
        quick_rewrite.MODEL = "small"

    def tearDown(self):
        quick_rewrite.MODEL, quick_rewrite.ask_model = self._old

    def answer(self, said=None, fail=None):
        def ask_model(text):
            if fail:
                raise fail
            return said
        quick_rewrite.ask_model = ask_model

    def test_off_without_a_model(self):
        quick_rewrite.MODEL = ""
        self.answer("turn on the tv")
        self.assertIsNone(quick_rewrite.rewrite("make the tv go"))

    def test_the_first_line_in_lower_case(self):
        self.answer("Turn on the TV\nI hope that helps")
        self.assertEqual(quick_rewrite.rewrite("make the tv go"), "turn on the tv")

    def test_none_and_nothing_are_not_a_command(self):
        for said in ("NONE", "none.", "", "   ", None, 5):
            self.answer(said)
            self.assertIsNone(quick_rewrite.rewrite("what is love"), repr(said))

    def test_trouble_is_not_a_command(self):
        for fail in (OSError("down"), TimeoutError(), ValueError("bad json"), KeyError("message")):
            self.answer(fail=fail)
            self.assertIsNone(quick_rewrite.rewrite("make the tv go"), repr(fail))

    def test_the_model_sees_the_examples_and_the_ask_last(self):
        chat = quick_rewrite.messages("make the tv go")
        self.assertEqual(chat[0]["role"], "system")
        self.assertEqual(chat[-1], {"role": "user", "content": "make the tv go"})
        self.assertEqual(len(chat), 2 + 2 * len(quick_rewrite.EXAMPLES))


if __name__ == "__main__":
    unittest.main()
