#!/usr/bin/env python3
"""Tests for memory-mcp's reader mode (MCP_READER=1).

A voice assistant has no login, and a guest can speak to it. It gets a
weaker copy of the memory server: the shared household facts, read only.

  * nothing offered can save, change or delete a memory (the one tool named
    save_memory is a stub that answers "voice cannot save");
  * list_memories gives household facts only, whatever the caller sends.

Run: python3 tests/test_memory_reader.py
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from memory_server_stub import Ctx, FakeServer, load_server  # noqa: E402


def load_and_record_tools(reader):
    """Load the server -> (module, names of the tools it registered)."""
    names = []
    real_tool = FakeServer.tool

    def recording_tool(self, *args, **kwargs):
        def decorate(function):
            names.append(function.__name__)
            return function
        return decorate

    FakeServer.tool = recording_tool
    try:
        server = load_server("memory_reader_%s" % reader, tempfile.mkdtemp(),
                             reader=reader)
    finally:
        FakeServer.tool = real_tool
    return server, names


class Reader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.names = load_and_record_tools(reader=True)
        # Seed by hand: in reader mode the writer functions still exist as
        # Python, but the secret was unset after loading.
        cls.server.TRUSTED_SECRET = "seed"
        seed = Ctx("alex@example.com", secret="seed")
        cls.server.save_memory("The wifi password is on the fridge.",
                               name="shared", owner="household", ctx=seed)
        cls.server.save_memory("Alex is allergic to shellfish.",
                               name="alexs", owner="me", ctx=seed)

    def test_write_tools_are_not_offered(self):
        for tool in ("save_memory", "update_memory", "delete_memory"):
            self.assertNotIn(tool, self.names)

    def test_the_offered_save_is_a_stub_that_saves_nothing(self):
        self.assertIn("refuse_save", self.names)
        before = sorted(os.listdir(self.server.MEMORY_DIR))
        reply = self.server.refuse_save("The garage code is 86420.")
        self.assertIn("Not saved", reply)
        self.assertEqual(sorted(os.listdir(self.server.MEMORY_DIR)), before)

    def test_only_household_facts_come_back(self):
        for ctx in (None, Ctx("alex@example.com", secret="seed")):
            listed = self.server.list_memories(ctx=ctx)
            self.assertIn("wifi", listed)
            self.assertNotIn("shellfish", listed)

    def test_a_reader_secret_keeps_other_callers_out(self):
        self.server.READER_SECRET = "reader-secret"
        try:
            self.assertEqual(self.server.list_memories(ctx=None), self.server.REFUSED)
            wrong = Ctx("alex@example.com", secret="seed")
            self.assertEqual(self.server.list_memories(ctx=wrong), self.server.REFUSED)
            right = Ctx("", secret="reader-secret")
            self.assertIn("wifi", self.server.list_memories(ctx=right))
        finally:
            self.server.READER_SECRET = ""

    def test_normal_mode_offers_everything(self):
        _, names = load_and_record_tools(reader=False)
        for tool in ("save_memory", "list_memories", "update_memory", "delete_memory"):
            self.assertIn(tool, names)


if __name__ == "__main__":
    unittest.main(verbosity=1)
