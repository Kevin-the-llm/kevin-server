#!/usr/bin/env python3
"""Tests for who may see and change which memory.

The chat server says who is logged in and proves it with a shared secret.
The server decides the owner itself; the model's `owner` argument can only
pick between "mine" and "household". The one that matters is
test_b_cannot_list_a: a regression there leaks one person's private notes
into another person's chat.

Run: python3 tests/test_memory_trusted.py
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from memory_server_stub import Ctx, load_server  # noqa: E402

ALEX = Ctx("alex@example.com")
SAM = Ctx("Sam@Example.com")          # case must not matter


class Trusted(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp()
        self.server = load_server("memory_trusted", self.directory)
        self.server.save_memory("The wifi password is on the fridge.",
                                name="shared", owner="household", ctx=ALEX)
        self.server.save_memory("Alex is allergic to shellfish.",
                                name="alexs", owner="me", ctx=ALEX)
        self.server.save_memory("Sam's passport expires in March.",
                                name="sams", owner="me", ctx=SAM)

    def test_b_cannot_list_a(self):
        listed = self.server.list_memories(ctx=SAM)
        self.assertIn("passport", listed)
        self.assertIn("wifi password", listed)
        self.assertNotIn("shellfish", listed)

    def test_a_cannot_list_b(self):
        listed = self.server.list_memories(ctx=ALEX)
        self.assertIn("shellfish", listed)
        self.assertNotIn("passport", listed)

    def test_model_cannot_file_a_fact_under_someone_else(self):
        self.server.save_memory("Planted.", name="planted", owner="alex", ctx=SAM)
        self.assertNotIn("Planted", self.server.list_memories(ctx=ALEX))
        self.assertIn("Planted", self.server.list_memories(ctx=SAM))

    def test_cannot_overwrite_someone_elses_fact_by_name(self):
        reply = self.server.save_memory("Overwritten.", name="alexs", owner="me", ctx=SAM)
        self.assertIn("already in use", reply)
        self.assertIn("shellfish", self.server.list_memories(ctx=ALEX))

    def test_cannot_update_or_delete_someone_elses_fact(self):
        self.assertIn("No memory named",
                      self.server.update_memory("alexs", content="x", ctx=SAM))
        self.assertIn("No memory named", self.server.delete_memory("alexs", ctx=SAM))
        self.assertIn("shellfish", self.server.list_memories(ctx=ALEX))

    def test_update_cannot_hand_a_fact_to_someone_else(self):
        self.server.update_memory("sams", owner="alex", ctx=SAM)
        self.assertIn("passport", self.server.list_memories(ctx=SAM))
        self.assertNotIn("passport", self.server.list_memories(ctx=ALEX))

    def test_own_facts_can_be_changed(self):
        self.assertIn("Updated", self.server.update_memory("sams", content="New.", ctx=SAM))
        self.assertIn("Deleted", self.server.delete_memory("sams", ctx=SAM))

    def test_an_owner_can_change_a_household_fact(self):
        self.assertIn("Updated", self.server.update_memory("shared", content="New.", ctx=ALEX))
        self.assertIn("Deleted", self.server.delete_memory("shared", ctx=ALEX))

    def test_only_an_owner_writes_household_facts(self):
        owners_only = self.server.OWNERS_ONLY
        for ctx in (SAM, Ctx(None)):
            self.assertEqual(self.server.save_memory("Planted.", name="planted", ctx=ctx),
                             owners_only)
            self.assertEqual(self.server.save_memory("Planted.", name="shared", ctx=ctx),
                             owners_only)
            self.assertEqual(self.server.update_memory("shared", content="x", ctx=ctx),
                             owners_only)
            self.assertEqual(self.server.delete_memory("shared", ctx=ctx), owners_only)
        self.assertEqual(self.server.update_memory("sams", owner="household", ctx=SAM),
                         owners_only)
        listed = self.server.list_memories(ctx=ALEX)
        self.assertIn("wifi password", listed)
        self.assertNotIn("Planted", listed)

    def test_no_owner_list_means_nobody_shares(self):
        server = load_server("memory_no_owners", tempfile.mkdtemp(), owners="")
        self.assertEqual(server.save_memory("Shared.", ctx=ALEX), server.OWNERS_ONLY)
        self.assertIn("Saved", server.save_memory("Mine.", owner="me", ctx=ALEX))

    def test_no_email_sees_the_shared_pool_only(self):
        for ctx in (Ctx(None), Ctx(""), Ctx("@example.com")):
            listed = self.server.list_memories(ctx=ctx)
            self.assertIn("wifi password", listed)
            self.assertNotIn("shellfish", listed)
            self.assertNotIn("passport", listed)

    def test_a_caller_without_the_right_secret_is_refused_everywhere(self):
        for bad in (Ctx("alex@example.com", secret="wrong"),
                    Ctx("alex@example.com", secret=None),
                    None):
            for reply in (self.server.list_memories(ctx=bad),
                          self.server.save_memory("x", ctx=bad),
                          self.server.update_memory("alexs", content="x", ctx=bad),
                          self.server.delete_memory("alexs", ctx=bad)):
                self.assertEqual(reply, self.server.REFUSED)
        self.assertIn("shellfish", self.server.list_memories(ctx=ALEX))

    def test_no_secret_configured_trusts_nobody(self):
        """An unset variable must not turn any secret into the right one."""
        server = load_server("memory_no_secret", self.directory, secret="")
        self.assertEqual(server.list_memories(ctx=Ctx("alex@example.com", secret="")),
                         server.REFUSED)
        self.assertEqual(server.list_memories(ctx=ALEX), server.REFUSED)


if __name__ == "__main__":
    unittest.main(verbosity=1)
