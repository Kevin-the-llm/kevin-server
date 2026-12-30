#!/usr/bin/env python3
"""Tests for who is who (people.py), moving old owner keys, and the address
list the apps read (discovery.py).

Run: python3 tests/test_errand_people.py
"""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))
os.environ["ERRAND_DB"] = os.path.join(tempfile.mkdtemp(), "people.db")
os.environ["ERRAND_OWNERS"] = "Jane.Doe@example.com, sam@example.com"

import discovery  # noqa: E402
import people  # noqa: E402
import push  # noqa: E402
import store  # noqa: E402


class Keys(unittest.TestCase):
    def test_a_key_is_the_whole_address(self):
        self.assertEqual(people.owner_key(" Jane.Doe@Example.com "), "jane.doe@example.com")
        self.assertNotEqual(people.owner_key("jane@example.com"),
                            people.owner_key("jane@other.example"))
        for not_an_address in ("", None, "jane", "a@b@c", "@x", "a@", "a b@x"):
            self.assertEqual(people.owner_key(not_an_address), "", not_an_address)

    def test_owners_are_read_as_addresses(self):
        self.assertEqual(people.OWNERS,
                         frozenset({"jane.doe@example.com", "sam@example.com"}))
        self.assertEqual(people.owners_from(""), frozenset())
        with self.assertRaises(ValueError):
            people.owners_from("jane-doe")

    def test_only_an_old_key_with_one_owner_moves(self):
        moves = people.old_keys_to_move({"jane.doe@example.com", "sam@example.com",
                                         "sam@other.example"})
        self.assertEqual(moves, {"jane-doe": "jane.doe@example.com"})

    def test_the_workers_own_rows_never_move_to_a_person(self):
        self.assertEqual(people.old_keys_to_move({"system@example.com"}), {})


class Move(unittest.TestCase):
    def test_old_rows_go_to_the_new_key_once(self):
        store.init()
        store.log("jane-doe", "created", "an old row")
        store.log("stranger", "created", "not an owner's row")
        with store._lock, store._db() as connection:
            connection.execute("INSERT INTO sites VALUES (?,?)", ("jane-doe", "example.com"))
        moved = store.move_owner_keys({"jane-doe": "jane.doe@example.com"})
        self.assertEqual(moved, 2)
        self.assertEqual(len(store.activity("jane.doe@example.com")), 1)
        self.assertEqual(store.activity("jane-doe"), [])
        self.assertEqual(len(store.activity("stranger")), 1)
        self.assertIn("example.com", store.approved_sites("jane.doe@example.com"))
        self.assertEqual(store.move_owner_keys({"jane-doe": "jane.doe@example.com"}), 0)


class Topics(unittest.TestCase):
    def test_a_topic_is_found_by_address_and_by_an_unshared_old_key(self):
        by_address = {"jane.doe@example.com": {"url": "new"}}
        self.assertEqual(push.topic_of("jane.doe@example.com", by_address), {"url": "new"})
        by_old_key = {"jane-doe": {"url": "old"}}
        self.assertEqual(push.topic_of("jane.doe@example.com", by_old_key), {"url": "old"})
        self.assertIsNone(push.topic_of("jane.doe@other.example", by_old_key))


class Discovery(unittest.TestCase):
    def test_only_plain_https_addresses_are_listed(self):
        env = {"KEVIN_ERRANDS_URL": "https://Errands.example.com/",
               "KEVIN_NTFY_URL": "http://ntfy.example.com",
               "KEVIN_MAIL_URL": "https://user:pw@mail.example.com",
               "KEVIN_CALENDAR_URL": "https://calendar.example.com",
               "KEVIN_TASKS_URL": "https://tasks.example.com",
               "KEVIN_MAPS_URL": "https://maps.example.com",
               "KEVIN_LINKS_URL": "https://links.example.com:8443",
               "KEVIN_SECURE_URL": "https://secure.example.com"}
        self.assertEqual(discovery.document(env), {
            "version": 1, "errands": "https://errands.example.com",
            "calendar": "https://calendar.example.com",
            "tasks": "https://tasks.example.com",
            "maps": "https://maps.example.com",
            "links": "https://links.example.com:8443",
            "secure": "https://secure.example.com"})

    def test_nothing_set_lists_nothing(self):
        self.assertEqual(discovery.document({}), {"version": 1})
        for bad in ("", "errands.example.com", "https://", "https://x/path",
                    "https://x/?a=1", "ftp://x", "https://x:port"):
            self.assertIsNone(discovery.clean_address(bad), bad)


if __name__ == "__main__":
    unittest.main(verbosity=1)
