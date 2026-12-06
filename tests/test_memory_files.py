#!/usr/bin/env python3
"""Tests for how memory-mcp writes and reads its markdown files.

Run: python3 tests/test_memory_files.py
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from memory_server_stub import Ctx, load_server  # noqa: E402


class Files(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp()
        self.server = load_server("memory_files", self.directory)

    def test_owner_round_trips(self):
        rendered = self.server._render("n", "d", "user", "body", "sam")
        self.assertIn("owner: sam", rendered)
        path = os.path.join(self.directory, "n.md")
        with open(path, "w") as memory_file:
            memory_file.write(rendered)
        self.assertEqual(self.server._parse(path)["owner"], "sam")

    def test_a_hand_written_file_without_an_owner_is_shared(self):
        path = os.path.join(self.directory, "old.md")
        with open(path, "w") as memory_file:
            memory_file.write("---\nname: old\ndescription: d\ntype: user\n---\n\nx\n")
        self.assertEqual(self.server._parse(path)["owner"], self.server.HOUSEHOLD)

    def test_garbage_owners_fold_to_the_shared_pool(self):
        # "!!!" is the regression: _slug() would turn it into a unique key that
        # no account matches, so the fact would be invisible to everyone.
        for bad in ("", None, "   ", "!!!", "///"):
            self.assertEqual(self.server._norm_owner(bad), self.server.HOUSEHOLD)
        self.assertEqual(self.server._norm_owner("Alex P"), "alex-p")

    def test_visibility(self):
        memories = [{"owner": "household"}, {"owner": "alex"}, {"owner": "sam"}]
        self.assertEqual(len(self.server._visible_to(memories, "alex")), 2)
        self.assertEqual(len(self.server._visible_to(memories, "")), 1)

    def test_the_index_lists_every_fact(self):
        self.server.TRUSTED_SECRET = "s"
        alex = Ctx("alex@example.com", secret="s")
        self.server.save_memory("Likes tea.", name="tea", owner="me", ctx=alex)
        with open(os.path.join(self.directory, "MEMORY.md")) as index_file:
            index = index_file.read()
        self.assertIn("[tea](tea.md) _(alex)_", index)


if __name__ == "__main__":
    unittest.main(verbosity=1)
