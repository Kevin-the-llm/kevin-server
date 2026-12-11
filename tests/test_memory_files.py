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

    def test_what_is_not_an_address_folds_to_the_shared_pool(self):
        for bad in ("", None, "   ", "!!!", "alex", "a@b@c", "a b@x"):
            self.assertEqual(self.server._person_key(bad), self.server.HOUSEHOLD)
        self.assertEqual(self.server._person_key(" Alex@Example.com "), "alex@example.com")

    def test_the_same_name_at_another_domain_is_another_person(self):
        self.server.TRUSTED_SECRET = "s"
        alex = Ctx("alex@example.com", secret="s")
        other_alex = Ctx("alex@other.example", secret="s")
        self.server.save_memory("Alex's door code is 4321.", name="code", owner="me", ctx=alex)
        self.assertIn("4321", self.server.list_memories(ctx=alex))
        self.assertNotIn("4321", self.server.list_memories(ctx=other_alex))

    def test_old_keys_move_to_the_listed_people(self):
        for name, owner in (("mine", "alex"), ("theirs", "sam"), ("shared", "household")):
            path = os.path.join(self.directory, name + ".md")
            with open(path, "w") as memory_file:
                memory_file.write("---\nname: %s\ndescription: d\ntype: user\n"
                                  "owner: %s\n---\n\nx\n" % (name, owner))
        moved = self.server.move_old_owner_keys(["Alex@example.com", "", "not-an-address"])
        self.assertEqual(moved, 1)
        owners = {}
        for name in ("mine", "theirs", "shared"):
            owners[name] = self.server._parse(os.path.join(self.directory, name + ".md"))["owner"]
        self.assertEqual(owners, {"mine": "alex@example.com", "theirs": "sam",
                                  "shared": "household"})
        self.assertEqual(self.server.move_old_owner_keys(["alex@example.com"]), 0)

    def test_two_people_with_one_old_key_are_left_alone(self):
        path = os.path.join(self.directory, "mine.md")
        with open(path, "w") as memory_file:
            memory_file.write("---\nname: mine\ndescription: d\ntype: user\nowner: alex\n---\n\nx\n")
        moved = self.server.move_old_owner_keys(["alex@example.com", "alex@other.example"])
        self.assertEqual(moved, 0)

    def test_shared_facts_never_move_to_a_person(self):
        path = os.path.join(self.directory, "shared.md")
        with open(path, "w") as memory_file:
            memory_file.write("---\nname: shared\ndescription: d\ntype: user\nowner: household\n---\n\nx\n")
        self.assertEqual(self.server.move_old_owner_keys(["household@example.com"]), 0)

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
        self.assertIn("[tea](tea.md) _(alex@example.com)_", index)


if __name__ == "__main__":
    unittest.main(verbosity=1)
