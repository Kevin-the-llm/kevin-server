"""What Kevin proposes, and the app's doors to it."""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))
FOLDER = tempfile.TemporaryDirectory()
os.environ["ERRAND_DB"] = os.path.join(FOLDER.name, "errands.db")

import proposals  # noqa: E402
import store  # noqa: E402

ANN, BEN = "ann@example.com", "ben@example.com"


class Case(unittest.TestCase):
    def setUp(self):
        store.init()
        with store._lock, store._db() as c:
            c.execute("DELETE FROM proposals")
        self.day = (store.now() + dt.timedelta(days=9)).date().isoformat()

    def add(self, who=ANN, **more):
        fields = dict(title="Dentist", start=self.day + "T15:00")
        fields.update(more)
        return proposals.add_event(who, **fields)

    def id_of(self, answer):
        return json.loads(answer.splitlines()[0])["id"]

    def post(self, proposal_id, state, result=None, who=ANN):
        body = {"state": state, "result": result}
        return proposals.for_app("POST", "/api/proposals/" + proposal_id, who, body)


class Forms(Case):
    def test_only_the_id_is_in_the_form(self):
        answer = self.add()
        self.assertEqual(set(json.loads(answer.splitlines()[0])), {"device", "id"})
        self.assertEqual(len(answer.splitlines()), 2)

    def test_bad_forms_are_refused_and_nothing_is_kept(self):
        yesterday = (store.now() - dt.timedelta(days=1)).date().isoformat()
        for bad in (dict(title=" "), dict(start="Tuesday"), dict(start=yesterday),
                    dict(start=self.day + "T3pm"), dict(start="2027-02-31T10:00"),
                    dict(end=self.day + "T14:00"), dict(end=self.day),
                    dict(start="2099-01-01")):
            with self.subTest(bad=bad):
                self.assertTrue(self.add(**bad).startswith("Not added."))
        self.assertEqual(store.open_proposals(ANN), [])

    def test_letters_that_cannot_be_seen_are_taken_out(self):
        proposal = store.proposal(ANN, self.id_of(self.add(title="Den\u202etist\nx")))
        self.assertEqual(proposal["content"]["title"], "Dentist x")

    def test_a_trip_keeps_its_last_day(self):
        proposal = store.proposal(ANN, self.id_of(self.add(start=self.day, end=self.day)))
        self.assertTrue(proposal["content"]["all_day"])
        self.assertEqual(proposal["content"]["end"], self.day)

    def test_five_wait_at_most(self):
        for _ in range(5):
            self.add()
        self.assertTrue(self.add().startswith("Not added. Five"))


class MoveAndDelete(Case):
    def kept(self, answer):
        return store.proposal(ANN, self.id_of(answer))

    def test_a_move_keeps_only_what_was_said(self):
        proposal = self.kept(proposals.move_event(ANN, " the dentist ", new_time="16:00"))
        self.assertEqual(proposal["kind"], "event_move")
        self.assertEqual(proposal["content"], {
            "title": "the dentist", "day": None, "new_day": None, "new_time": "16:00"})

    def test_a_move_to_another_day(self):
        proposal = self.kept(proposals.move_event(ANN, "dentist", self.day, self.day))
        self.assertEqual(proposal["content"], {
            "title": "dentist", "day": self.day, "new_day": self.day, "new_time": None})

    def test_a_delete(self):
        proposal = self.kept(proposals.delete_event(ANN, "dentist", self.day))
        self.assertEqual(proposal["kind"], "event_delete")
        self.assertEqual(proposal["content"], {"title": "dentist", "day": self.day})

    def test_bad_moves_are_refused_and_nothing_is_kept(self):
        yesterday = (store.now() - dt.timedelta(days=1)).date().isoformat()
        good = dict(title="dentist", new_day=self.day)
        for bad in (dict(title=" "), dict(new_day=""), dict(new_day=yesterday),
                    dict(new_day="Thursday"), dict(new_day=self.day + "T15:00"),
                    dict(new_day="2027-02-31"), dict(day="today"),
                    dict(new_time="4pm"), dict(new_time="24:00")):
            with self.subTest(bad=bad):
                answer = proposals.move_event(ANN, **{**good, **bad})
                self.assertTrue(answer.startswith("Not moved."))
        self.assertEqual(store.open_proposals(ANN), [])

    def test_a_delete_needs_a_title_and_a_real_day(self):
        self.assertTrue(proposals.delete_event(ANN, "").startswith("Not deleted."))
        self.assertTrue(proposals.delete_event(ANN, "x", "soon").startswith("Not deleted."))
        self.assertEqual(store.open_proposals(ANN), [])

    def test_kevin_is_told_not_to_say_that_it_is_done(self):
        for answer in (proposals.move_event(ANN, "dentist", new_day=self.day),
                       proposals.delete_event(ANN, "dentist")):
            form, words = answer.splitlines()
            self.assertEqual(set(json.loads(form)), {"device", "id"})
            self.assertIn("Do not say that it is done.", words)


class Emails(Case):
    def kept(self, answer):
        return store.proposal(ANN, self.id_of(answer))

    def test_a_new_email_keeps_every_word_and_line(self):
        message = "Hi Sam,\n\nI'm late. 👩‍👧\n\nAnn"
        proposal = self.kept(proposals.write_email(ANN, " Sam ", "Late\nagain", message))
        self.assertEqual(proposal["kind"], "email_new")
        self.assertEqual(proposal["content"], {
            "to": "Sam", "subject": "Late again", "message": message})

    def test_a_reply_keeps_what_was_said(self):
        proposal = self.kept(proposals.reply_email(ANN, "Dr. Lee", "", "Tuesday works"))
        self.assertEqual(proposal["kind"], "email_reply")
        self.assertEqual(proposal["content"], {
            "sender": "Dr. Lee", "about": "", "what_to_say": "Tuesday works"})

    def test_letters_that_cannot_be_seen_are_taken_out(self):
        proposal = self.kept(proposals.write_email(ANN, "sam​@x", "", "a‮b\r\nc"))
        self.assertEqual(proposal["content"]["to"], "sam@x")
        self.assertEqual(proposal["content"]["message"], "ab\nc")

    def test_a_long_text_is_refused_and_never_cut(self):
        longest = proposals.write_email(ANN, "Sam", "", "x" * proposals.MAX_MESSAGE)
        self.assertEqual(len(self.kept(longest)["content"]["message"]), 4000)
        too_long = [
            proposals.write_email(ANN, "Sam", "", "x" * (proposals.MAX_MESSAGE + 1)),
            proposals.reply_email(ANN, "Lee", "", "x" * (proposals.MAX_WHAT_TO_SAY + 1))]
        for answer in too_long:
            self.assertTrue(answer.startswith("Not written."), answer)
        self.assertEqual(len(store.open_proposals(ANN)), 1)

    def test_half_an_email_is_refused(self):
        for answer in (proposals.write_email(ANN, " ", "Hi", "Hello"),
                       proposals.write_email(ANN, "Sam", "Hi", " \n "),
                       proposals.reply_email(ANN, "", " ", "Yes"),
                       proposals.reply_email(ANN, "Lee", "", "")):
            self.assertTrue(answer.startswith("Not written."), answer)
        self.assertEqual(store.open_proposals(ANN), [])

    def test_the_answer_says_that_nothing_is_sent(self):
        form, words = proposals.write_email(ANN, "Sam", "", "Secret words").splitlines()
        self.assertEqual(set(json.loads(form)), {"device", "id"})
        self.assertIn("Nothing is sent until the person taps Send.", words)
        self.assertNotIn("Secret", form + words)


class Doors(Case):
    def test_nobody_sees_another_persons(self):
        proposal_id = self.id_of(self.add())
        code, _ = proposals.for_app("GET", "/api/proposals/" + proposal_id, BEN)
        self.assertEqual(code, 404)
        self.assertEqual(self.post(proposal_id, "doing", who=BEN)[0], 404)

    def test_only_one_phone_gets_to_do_it(self):
        proposal_id = self.id_of(self.add())
        self.assertEqual(self.post(proposal_id, "doing")[0], 200)
        self.assertEqual(self.post(proposal_id, "doing")[0], 409)

    def test_done_then_undone_keeps_the_result(self):
        proposal_id = self.id_of(self.add())
        self.post(proposal_id, "doing")
        self.post(proposal_id, "done", {"event_id": proposal_id})
        code, answer = self.post(proposal_id, "undone")
        self.assertEqual((code, answer["state"]), (200, "undone"))
        self.assertEqual(answer["result"], {"event_id": proposal_id})

    def test_a_done_one_is_not_done_again(self):
        proposal_id = self.id_of(self.add())
        self.post(proposal_id, "doing")
        self.post(proposal_id, "done")
        for state in ("doing", "open", "dropped", None):
            self.assertEqual(self.post(proposal_id, state)[0], 409)

    def test_a_stuck_one_may_start_again(self):
        proposal_id = self.id_of(self.add())
        self.post(proposal_id, "doing")
        old = (store.now() - dt.timedelta(minutes=3)).isoformat()
        with store._lock, store._db() as c:
            c.execute("UPDATE proposals SET changed=?", (old,))
        self.assertEqual(self.post(proposal_id, "doing")[0], 200)

    def test_a_stuck_email_never_starts_again(self):
        proposal_id = store.add_proposal(
            ANN, "email_new", {}, store.now() + dt.timedelta(hours=1))
        self.post(proposal_id, "doing")
        old = (store.now() - dt.timedelta(minutes=3)).isoformat()
        with store._lock, store._db() as c:
            c.execute("UPDATE proposals SET changed=?", (old,))
        self.assertEqual(self.post(proposal_id, "doing")[0], 409)
        self.assertEqual(self.post(proposal_id, "unclear")[0], 200)

    def test_an_old_one_is_over(self):
        proposal_id = self.id_of(self.add())
        with store._lock, store._db() as c:
            c.execute("UPDATE proposals SET expires=?", (store.iso(store.now()),))
        self.assertEqual(store.open_proposals(ANN), [])
        self.assertEqual(self.post(proposal_id, "doing")[0], 409)


if __name__ == "__main__":
    unittest.main()
