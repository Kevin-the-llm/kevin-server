#!/usr/bin/env python3
"""Tests for the to-dos Kevin finds on his own: what is added, and what asks first.

Run: python3 tests/test_errand_found_tasks.py
"""
import datetime as dt
import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))
os.environ["ERRAND_DB"] = os.path.join(tempfile.mkdtemp(), "found.db")

import found_tasks  # noqa: E402
import store  # noqa: E402
import tasks  # noqa: E402

ANN, BEN = "ann@example.com", "ben@example.com"
NOW = dt.datetime(2027, 1, 8, 12, tzinfo=dt.timezone.utc)


class FoundTasks(unittest.TestCase):
    """Kevin Tasks is a list of (person, title, day, key)."""

    def setUp(self):
        store.init()
        with store._lock, store._db() as connection:
            connection.execute("DELETE FROM found_tasks")
            connection.execute("DELETE FROM activity")
        self.added = []
        self.keys = []
        self.links = []
        self.problem = None
        self.now = NOW
        self.patch(tasks, "is_on", lambda: True)
        self.patch(tasks, "add", self.add)
        self.patch(store, "now", lambda: self.now)

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def add(self, person, title, day=None, key=None, links=None):
        self.keys.append(key)
        self.links.append(links)
        if self.problem:
            raise self.problem
        self.added.append((person, title, day, key))
        return "task-%d" % len(self.added)

    def find(self, title="Send the form back", written_by="others", person=ANN, **changes):
        form = {"title": title, "date": "2027-01-09", "source": "email",
                "written_by": written_by}
        form.update(changes)
        return found_tasks.for_service("POST", "/api/service/tasks", person, form)

    def waiting(self, person=ANN):
        return found_tasks.for_app("GET", "/api/found-tasks", person)[1]

    def answer(self, found_id, keep, person=ANN):
        return found_tasks.for_app("POST", "/api/found-tasks/" + found_id, person, {"keep": keep})

    def test_own_words_are_added_at_once_with_an_undo(self):
        status, answer = self.find("Call the vet", "person", date=None)
        self.assertEqual(status, 200)
        self.assertIsNotNone(answer["id"])
        self.assertEqual([added[:3] for added in self.added], [(ANN, "Call the vet", None)])
        row = store.activity(ANN)[0]
        self.assertEqual((row["what"], row["detail"], row["errand"]),
                         ("todo-added", "Call the vet", "task-1"))
        self.assertEqual(self.waiting(), [])

    def test_somebody_elses_words_wait_for_a_yes(self):
        found_id = self.find()[1]["id"]
        self.assertEqual(self.added, [])
        self.assertEqual(self.waiting(), [{"id": found_id, "title": "Send the form back",
                                           "date": "2027-01-09", "source": "email",
                                           "link": None}])
        self.assertEqual(self.answer(found_id, True)[0], 200)
        self.assertEqual(self.added, [(ANN, "Send the form back", "2027-01-09", found_id)])
        self.assertEqual(self.waiting(), [])
        self.assertEqual(self.answer(found_id, True)[0], 404)
        self.assertEqual(len(self.added), 1)

    def test_a_task_from_an_email_links_back_to_it(self):
        link = {"url": "https://mail.example.com/#/email/m_12ab", "title": "The email it came from"}
        with mock.patch.dict(os.environ, {"KEVIN_MAIL_URL": "https://mail.example.com"}):
            self.find("Call the vet", "person", source_id="m_12ab")
            self.answer(self.find(source_id="m_12ab")[1]["id"], True)
            self.find("Buy milk", "person", source="text", source_id="m_12ab")
            self.find("Feed the cat", "person", source_id="../m_12ab")
            self.find("Water the plants", "person")
        self.find("Wash the car", "person", source_id="m_12ab")
        self.assertEqual(self.links, [[link], [link], [], [], [], []])
        self.assertEqual(self.find("Sweep", source_id=5)[0], 400)

    def test_an_older_database_gets_the_new_column(self):
        older = os.path.join(tempfile.mkdtemp(), "older.db")
        connection = sqlite3.connect(older)
        connection.execute("CREATE TABLE found_tasks (id TEXT PRIMARY KEY, owner TEXT NOT NULL, "
                           "title TEXT NOT NULL, day TEXT, source TEXT NOT NULL, "
                           "state TEXT NOT NULL, created TEXT NOT NULL)")
        connection.execute("INSERT INTO found_tasks VALUES ('f1', ?, 'Old one', NULL, 'email', "
                           "'waiting', ?)", (ANN, store.iso(NOW)))
        connection.commit()
        connection.close()
        with mock.patch.object(store, "DB", older):
            store.init()
            store.init()
            self.assertEqual([found["title"] for found in self.waiting()], ["Old one"])
            self.assertIsNone(store.found_tasks(ANN, NOW, ("waiting",))[0]["source_id"])

    def test_a_no_counts_for_the_next_messages_too(self):
        self.answer(self.find()[1]["id"], False)
        self.assertEqual((self.added, self.waiting()), ([], []))
        self.assertEqual(self.find("Send back the FORM!"), (200, {"id": None}))
        self.now = NOW + dt.timedelta(days=4)
        self.assertIsNotNone(self.find()[1]["id"])

    def test_what_was_added_in_the_chat_is_not_added_again(self):
        store.log(ANN, "todo-added", "Buy milk", "task-0")
        self.assertEqual(self.find("Buy milk", "person"), (200, {"id": None}))
        self.assertEqual(self.added, [])
        self.assertIsNotNone(self.find("Buy milk", "person", BEN)[1]["id"])

    def test_nobody_else_sees_or_answers_it(self):
        found_id = self.find()[1]["id"]
        self.assertEqual(self.waiting(BEN), [])
        self.assertEqual(self.answer(found_id, True, BEN)[0], 404)
        path = "/api/service/tasks/" + found_id
        self.assertEqual(found_tasks.for_service("DELETE", path, BEN, None)[0], 404)
        self.assertEqual(len(self.waiting()), 1)

    def test_taken_back_and_found_again(self):
        path = "/api/service/tasks/" + self.find()[1]["id"]
        self.assertEqual(found_tasks.for_service("DELETE", path, ANN, None)[0], 200)
        self.assertEqual(found_tasks.for_service("DELETE", path, ANN, None)[0], 404)
        self.assertEqual(self.waiting(), [])
        self.assertIsNotNone(self.find()[1]["id"])

    def test_kevin_tasks_is_down(self):
        self.problem = tasks.Unavailable("Kevin Tasks did not answer.")
        self.assertEqual(self.find("Call the vet", "person")[0], 502)
        found_id = self.find()[1]["id"]
        self.assertEqual(self.answer(found_id, True)[0], 502)
        self.assertEqual(len(self.waiting()), 1)
        self.problem = None
        self.assertEqual(self.find("Call the vet", "person")[0], 200)
        self.assertEqual(self.answer(found_id, True)[0], 200)

    def test_a_lost_answer_makes_no_second_task(self):
        self.problem = tasks.Unavailable("Kevin Tasks did not answer.")
        self.find("Call the vet", "person")
        self.problem = None
        self.find("Call the vet", "person")
        self.find("Call the dentist", "person")
        self.find("Call the vet", "person", BEN)
        self.assertEqual(self.keys[0], self.keys[1])
        self.assertEqual(len(set(self.keys)), 3)

    def test_a_person_without_kevin_tasks(self):
        self.problem = tasks.Missing("no account")
        self.assertEqual(self.find("Call the vet", "person"), (200, {"id": None}))
        status, answer = self.answer(self.find()[1]["id"], True)
        self.assertEqual(status, 409)
        self.assertIn("Open Kevin Tasks", answer["error"])
        self.assertEqual(len(self.waiting()), 1)

    def test_an_old_question_goes_away(self):
        self.find()
        self.now = NOW + found_tasks.WAITS_FOR + dt.timedelta(days=1)
        self.assertEqual(self.waiting(), [])

    def test_only_so_many_wait(self):
        for number in range(found_tasks.MAX_WAITING):
            self.find("Send form %d" % number)
        self.assertEqual(self.find("Send one more")[0], 409)

    def test_wrong_forms_and_paths(self):
        for changes in ({"title": " "}, {"title": 5}, {"date": "Friday"}, {"date": 5},
                        {"source": "E mail"}, {"written_by": "kevin"}):
            self.assertEqual(self.find(**changes)[0], 400, changes)
        self.assertEqual(found_tasks.for_service("POST", "/api/service/tasks", ANN, None)[0], 400)
        path = "/api/found-tasks/" + str(uuid.uuid4())
        self.assertEqual(found_tasks.for_app("POST", path, ANN, {"keep": "yes"})[0], 400)
        self.assertEqual(found_tasks.for_app("POST", path, ANN, {"keep": True})[0], 404)
        self.assertEqual(found_tasks.for_app("GET", path, ANN)[0], 404)

    def test_without_kevin_tasks_nothing_is_kept(self):
        self.patch(tasks, "is_on", lambda: False)
        self.assertEqual(self.find()[0], 404)
        self.assertEqual(self.waiting(), [])


if __name__ == "__main__":
    unittest.main()
