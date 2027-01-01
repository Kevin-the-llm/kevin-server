#!/usr/bin/env python3
"""Tests for the debug logs that apps send (errand-runner/debug_logs.py).

Run: python3 tests/test_errand_debug_logs.py
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))

import debug_logs  # noqa: E402


class DebugLogs(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        # A folder that is not there yet, as on the first log.
        self.folder = os.path.join(home.name, "debug-logs")
        patch = mock.patch.object(debug_logs, "FOLDER", self.folder)
        patch.start()
        self.addCleanup(patch.stop)

    def read(self, name):
        with open(os.path.join(self.folder, name), encoding="utf-8") as file:
            return file.read()

    def test_a_log_is_kept_with_who_sent_it(self):
        name = debug_logs.keep("kid@x", {"app": "Kevin Texts", "log": "Errors\nNone\n"})
        kept = self.read(name)
        self.assertTrue(kept.startswith("From: kid@x\nApp: Kevin Texts\nReceived: "), kept)
        self.assertTrue(kept.endswith("\n\nErrors\nNone\n"), kept)

    def test_control_characters_are_left_out(self):
        form = {"app": "Kevin\nTexts", "log": "a\x1b[2Jb\rc"}
        kept = self.read(debug_logs.keep("kid@x", form))
        self.assertIn("App: Kevin Texts\n", kept)
        self.assertTrue(kept.endswith("a[2Jbc\n"), kept)

    def test_what_is_not_a_log_is_refused(self):
        for form in (None, [], {}, {"app": "Kevin Texts"}, {"app": "Kevin Texts", "log": 5},
                     {"app": "Kevin Texts", "log": " \n"}, {"app": "", "log": "Errors"}):
            with self.assertRaises(debug_logs.Invalid, msg=repr(form)):
                debug_logs.keep("kid@x", form)
        self.assertFalse(os.path.exists(self.folder))

    def test_only_the_newest_stay(self):
        os.makedirs(self.folder)
        for day in range(1, 5):
            path = os.path.join(self.folder, "2026010%d-000000-aaaaaa.txt" % day)
            with open(path, "w", encoding="utf-8"):
                pass
        with mock.patch.object(debug_logs, "MOST_KEPT", 2):
            newest = debug_logs.keep("kid@x", {"app": "Kevin Texts", "log": "Errors"})
        self.assertEqual(sorted(os.listdir(self.folder)),
                         ["20260104-000000-aaaaaa.txt", newest])

    def test_an_old_log_that_is_already_gone_does_no_harm(self):
        with mock.patch.object(debug_logs, "MOST_KEPT", 1):
            with mock.patch.object(debug_logs.os, "remove", side_effect=FileNotFoundError):
                debug_logs.keep("kid@x", {"app": "Kevin Texts", "log": "first"})
                debug_logs.keep("kid@x", {"app": "Kevin Texts", "log": "second"})
        self.assertEqual(len(os.listdir(self.folder)), 2)


if __name__ == "__main__":
    unittest.main()
