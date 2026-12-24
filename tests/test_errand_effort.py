#!/usr/bin/env python3
"""Tests for the easy or hard check (errand-runner/effort.py).
No network: the model is stood in.

Run: python3 tests/test_errand_effort.py
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))

import effort  # noqa: E402


class ShouldThink(unittest.TestCase):
    def setUp(self):
        self._old = (effort.MODEL, effort.ask_model)
        effort.MODEL = "chat-model"

    def tearDown(self):
        effort.MODEL, effort.ask_model = self._old

    def answer(self, said=None, fail=None):
        def ask_model(text):
            if fail:
                raise fail
            return said
        effort.ask_model = ask_model

    def test_an_easy_ask_needs_no_thinking(self):
        for said in ("EASY", "easy", " Easy.\n"):
            self.answer(said)
            self.assertFalse(effort.should_think("good morning"), repr(said))

    def test_everything_but_easy_means_think(self):
        for said in ("HARD", "", "EASY or HARD", "not easy", None, 5):
            self.answer(said)
            self.assertTrue(effort.should_think("plan my week"), repr(said))

    def test_trouble_means_think(self):
        for fail in (OSError("down"), TimeoutError(), ValueError("bad json"), KeyError("message")):
            self.answer(fail=fail)
            self.assertTrue(effort.should_think("good morning"), repr(fail))

    def test_off_without_a_model(self):
        effort.MODEL = ""
        self.answer("EASY")
        self.assertTrue(effort.should_think("good morning"))

    def test_an_empty_long_or_odd_ask_never_reaches_the_model(self):
        self.answer(fail=AssertionError("asked the model"))
        for text in ("", "  ", "a" * (effort.MAX_LETTERS + 1), None, 5):
            self.assertTrue(effort.should_think(text), repr(text)[:20])

    def test_the_model_sees_the_examples_and_the_ask_last(self):
        chat = effort.messages("good morning")
        self.assertEqual(chat[0]["role"], "system")
        self.assertEqual(chat[-1], {"role": "user", "content": "good morning"})
        self.assertEqual(len(chat), 2 + 2 * len(effort.EXAMPLES))


if __name__ == "__main__":
    unittest.main()
