"""The errand runner's two app doors: the voice door lets any signed-in
account in; every other door is for errand owners only. mcp is stood in by a
fake, so the server module loads in CI."""
import datetime as dt
import io
import json
import os
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))
os.environ.update(ERRAND_OWNERS="owner.one@x,owner.two@x", CHAT_URL="http://chat",
                  ERRAND_DB=os.path.join(os.environ.get("TMPDIR", "/tmp"), "doors-test.db"))


class _MCP:
    def __init__(self, *a, **k):
        pass

    def tool(self, *a, **k):
        return lambda f: f

    def custom_route(self, *a, **k):
        return lambda f: f


fake = types.ModuleType("mcp.server.mcpserver")
fake.MCPServer, fake.Context = _MCP, object
for name in ("mcp", "mcp.server"):
    sys.modules.setdefault(name, types.ModuleType(name))
sys.modules["mcp.server.mcpserver"] = fake

import server  # noqa: E402


class Doors(unittest.TestCase):
    def setUp(self):
        server._logins.clear()
        now = time.time()
        server._logins.update({"t-guest": ("guest", now), "t-owner": ("owner.one@x", now)})

    def test_the_guest_account_gets_the_voice_door_only(self):
        self.assertEqual(server.app_account("t-guest"), "guest")
        self.assertIsNone(server.app_owner("t-guest"))

    def test_an_owner_gets_both(self):
        self.assertEqual(server.app_account("t-owner"), "owner.one@x")
        self.assertEqual(server.app_owner("t-owner"), "owner.one@x")

    def test_each_chat_server_names_its_login_path(self):
        real = server.CHAT_SERVER
        self.addCleanup(setattr, server, "CHAT_SERVER", real)
        server.CHAT_SERVER = "librechat"
        self.assertEqual(server.who_am_i_path(), "/api/user")
        server.CHAT_SERVER = "openwebui"
        self.assertEqual(server.who_am_i_path(), "/api/v1/auths/")
        server.CHAT_SERVER = "other"
        with self.assertRaises(ValueError):
            server.who_am_i_path()

    def test_a_pending_open_webui_account_is_nobody(self):
        class Answer(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *exc_info):
                return False

        answers = {"t-pending": {"email": "owner.one@x", "role": "pending"},
                   "t-user": {"email": "owner.one@x", "role": "user"}}

        def fake_urlopen(request, timeout=None):
            token = request.get_header("Authorization").split(" ", 1)[1]
            return Answer(json.dumps(answers[token]).encode())

        real_urlopen = server.urllib.request.urlopen
        real_chat_url = server.CHAT_URL
        self.addCleanup(setattr, server.urllib.request, "urlopen", real_urlopen)
        self.addCleanup(setattr, server, "CHAT_URL", real_chat_url)
        server.urllib.request.urlopen = fake_urlopen
        server.CHAT_URL = "http://chat.invalid"
        self.assertIsNone(server.app_account("t-pending"))
        self.assertEqual(server.app_account("t-user"), "owner.one@x")

    def test_no_login_gets_nothing(self):
        self.assertIsNone(server.app_account(""))
        self.assertIsNone(server.app_owner(None))



class ReminderTools(unittest.TestCase):
    """What the chat tools let a login do that is not an owner."""

    def setUp(self):
        server.store.init()
        with server.store._lock, server.store._db() as c:
            c.execute("DELETE FROM errands")
        real_secret = server.TRUSTED_SECRET
        self.addCleanup(setattr, server, "TRUSTED_SECRET", real_secret)
        server.TRUSTED_SECRET = "s3cret"

    def asked_by(self, email, secret="s3cret"):
        headers = {"X-MCP-Secret": secret, "X-User-Email": email}
        return types.SimpleNamespace(headers=headers)

    def remind(self, ctx):
        at = (server.store.now() + dt.timedelta(hours=1)).isoformat()
        return server.create_errand("remind", {"at": at, "text": "Bins"}, ctx=ctx)

    def test_any_login_sets_sees_and_cancels_its_own_reminder(self):
        kid = self.asked_by("kid@x")
        self.assertIn("Set up", self.remind(kid))
        reminder = server.store.of("kid@x")[0]
        self.assertIn("Bins", server.list_errands(ctx=kid))

        sibling = self.asked_by("sibling@x")
        self.assertEqual(server.list_errands(ctx=sibling), "No errands are running.")
        self.assertIn("No running errand", server.cancel_errand(reminder["id"], ctx=sibling))

        self.assertIn("Stopped", server.cancel_errand(reminder["id"], ctx=kid))
        self.assertEqual(server.store.of("kid@x"), [])

    def test_other_errands_stay_with_the_owners(self):
        self.assertEqual(server.create_errand("calendar_soon", {}, ctx=self.asked_by("kid@x")),
                         server.ONLY_REMINDERS)
        self.assertIn("Set up", server.create_errand(
            "calendar_soon", {}, ctx=self.asked_by("owner.one@x")))

    def test_a_caller_without_the_secret_or_a_name_gets_nothing(self):
        self.assertEqual(self.remind(self.asked_by("kid@x", secret="guess")),
                         server.NOT_PROVEN)
        self.assertEqual(self.remind(self.asked_by("")), server.NOT_FOR_YOU)


class PersonalTools(unittest.TestCase):
    """Whose calendar and mail the tools are for, and who may ask."""

    def setUp(self):
        server.store.init()
        self.forget_proposals()
        self.addCleanup(self.forget_proposals)
        self.replace(server, "TRUSTED_SECRET", "s3cret")
        self.replace(server.proposals, "CALENDAR_PEOPLE", frozenset({"kid@x"}))
        self.home_assistant_events = []
        self.replace(server.ha, "add_event",
                     lambda title, start, end: self.home_assistant_events.append(title))
        self.start = (server.store.now() + dt.timedelta(days=3)).strftime("%Y-%m-%dT15:00")

    def forget_proposals(self):
        with server.store._lock, server.store._db() as c:
            c.execute("DELETE FROM proposals")

    def replace(self, owner, name, value):
        self.addCleanup(setattr, owner, name, getattr(owner, name))
        setattr(owner, name, value)

    def ask(self, email, secret="s3cret", start=None, said_day=""):
        headers = {"X-MCP-Secret": secret, "X-User-Email": email}
        return server.add_event("Dentist", said_day, start or self.start,
                                ctx=types.SimpleNamespace(headers=headers))

    def test_a_listed_person_gets_a_proposal_also_when_not_an_owner(self):
        form = json.loads(self.ask("kid@x").splitlines()[0])
        waiting = server.store.open_proposals("kid@x")
        self.assertEqual([proposal["id"] for proposal in waiting], [form["id"]])
        self.assertEqual(self.home_assistant_events, [])

    def test_an_owner_who_is_not_listed_keeps_kevins_own_calendar(self):
        self.assertIn("Added to Kevin's calendar", self.ask("owner.one@x"))
        self.assertEqual(self.home_assistant_events, ["Dentist"])
        self.assertTrue(self.ask("owner.one@x", start=self.start[:10]).startswith("Not added."))
        self.assertIn("Dentist, Friday ", self.ask("owner.one@x", said_day="this Friday"))
        self.assertIn("Dentist, Friday ", self.ask(
            "owner.one@x", start=self.start + ":00-06:00", said_day="this Friday"))
        self.assertEqual(server.store.open_proposals("owner.one@x"), [])

    def test_nobody_else_can_ask(self):
        self.assertEqual(self.ask("guest@x"), server.NOT_FOR_YOU)
        self.assertEqual(self.ask("kid@x", secret="guess"), server.NOT_PROVEN)
        self.assertEqual(server.store.open_proposals("kid@x"), [])
        self.assertEqual(self.home_assistant_events, [])

    def test_only_a_listed_person_can_move_and_delete(self):
        def ask_both(email, secret="s3cret"):
            headers = {"X-MCP-Secret": secret, "X-User-Email": email}
            ctx = types.SimpleNamespace(headers=headers)
            return [server.move_event("dentist", "", new_time="16:00", ctx=ctx),
                    server.delete_event("dentist", ctx=ctx)]

        self.assertEqual(ask_both("owner.one@x"), [server.NOT_FOR_YOU] * 2)
        self.assertEqual(ask_both("kid@x", secret="guess"), [server.NOT_PROVEN] * 2)
        self.assertEqual(server.store.open_proposals("kid@x"), [])
        ask_both("kid@x")
        kinds = [proposal["kind"] for proposal in server.store.open_proposals("kid@x")]
        self.assertEqual(kinds, ["event_move", "event_delete"])

    def test_only_a_listed_person_can_have_emails_written(self):
        def ask_both(email, secret="s3cret"):
            headers = {"X-MCP-Secret": secret, "X-User-Email": email}
            ctx = types.SimpleNamespace(headers=headers)
            return [server.write_email("Sam", "Hi", "I'm late", ctx=ctx),
                    server.reply_email("Yes", sender="Lee", ctx=ctx)]

        # The calendar's list does not count for emails.
        self.assertEqual(ask_both("kid@x"), [server.NOT_FOR_YOU] * 2)
        self.replace(server.proposals, "MAIL_PEOPLE", frozenset({"ann@x"}))
        self.assertEqual(ask_both("ann@x", secret="guess"), [server.NOT_PROVEN] * 2)
        self.assertEqual(server.store.open_proposals("ann@x"), [])
        ask_both("ann@x")
        kinds = [proposal["kind"] for proposal in server.store.open_proposals("ann@x")]
        self.assertEqual(kinds, ["email_new", "email_reply"])


class Routes(unittest.TestCase):
    """Each door, over real HTTP, with a guest login and an owner login."""

    @classmethod
    def setUpClass(cls):
        import http.server
        import threading
        cls.voices_said = []
        # Put back in tearDownClass: other test files use the real ones.
        cls.real = (server.voice.say, server.voice.hear, server.store.log)
        server.voice.say = lambda text, voice=None: (
            cls.voices_said.append(voice) or ("audio/wav", b"RIFF-fake"))
        server.voice.hear = lambda audio: "hello"
        server.store.log = lambda *a, **k: None
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), server.Api)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.httpd.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        server.voice.say, server.voice.hear, server.store.log = cls.real

    def setUp(self):
        now = time.time()
        server._logins.update({"t-guest": ("guest", now), "t-owner": ("owner.one@x", now)})

    def call(self, method, path, token, body=b"{}", length=None):
        import http.client
        c = http.client.HTTPConnection(self.base[7:], timeout=5)
        h = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        if length is not None:
            c.putrequest(method, path)
            for k, v in h.items():
                c.putheader(k, v)
            c.putheader("Content-Length", str(length))
            c.endheaders()
        else:
            c.request(method, path, body=body if method == "POST" else None, headers=h)
        r = c.getresponse()
        out = (r.status, r.read())
        c.close()
        return out

    def test_the_guest_account_gets_the_voice_doors(self):
        self.assertEqual(self.call("POST", "/api/voice/tts", "t-guest", b'{"text":"hi"}')[0], 200)
        status, raw = self.call("POST", "/api/voice/stt", "t-guest", b"RIFFsound")
        self.assertEqual((status, json.loads(raw)), (200, {"text": "hello"}))

    def test_the_guest_account_gets_no_other_door(self):
        for method, path in (("GET", "/api/errands"), ("GET", "/api/approvals"),
                             ("GET", "/api/activity"),
                             ("POST", "/api/mutes"), ("POST", "/api/approvals/a0123456789"),
                             ("GET", "/api/quiet"), ("POST", "/api/quiet"),
                             ("GET", "/api/place"), ("POST", "/api/place"),
                             ("POST", "/api/activity/1/undo")):
            self.assertEqual(self.call(method, path, "t-guest")[0], 401, path)

    def test_the_old_private_doors_are_gone(self):
        for method, path in (("GET", "/api/voices"), ("POST", "/api/voices/enroll"),
                             ("GET", "/api/birthday"), ("GET", "/api/sources/5")):
            self.assertIn(self.call(method, path, "t-owner")[0], (400, 404), path)

    def test_an_owner_sets_and_resets_their_own_quiet_hours(self):
        server.store.init()
        self.call("POST", "/api/quiet", "t-owner", b'{"reset": true}')
        status, raw = self.call("GET", "/api/quiet", "t-owner")
        self.assertEqual((status, json.loads(raw)["own"]), (200, False))
        status, raw = self.call("POST", "/api/quiet", "t-owner", b'{"from": 21, "to": 8}')
        self.assertEqual((status, json.loads(raw)), (200, {"from": 21, "to": 8, "own": True}))
        self.assertEqual(json.loads(self.call("GET", "/api/quiet", "t-owner")[1])["from"], 21)
        status, raw = self.call("POST", "/api/quiet", "t-owner", b'{"reset": true}')
        self.assertEqual((status, json.loads(raw)["own"]), (200, False))

    def test_any_account_picks_kevins_voice(self):
        server.store.init()
        status, raw = self.call("GET", "/api/voice/choice", "t-guest")
        got = json.loads(raw)
        self.assertEqual(status, 200)
        self.assertEqual(len(got["choices"]), 4)
        status, raw = self.call("POST", "/api/voice/choice", "t-guest",
                                b'{"voice": "en_US-amy-medium"}')
        self.assertEqual((status, json.loads(raw)["voice"]), (200, "en_US-amy-medium"))
        self.assertEqual(server.account_voice("guest"), "en_US-amy-medium")
        self.assertEqual(server.account_voice("owner.one@x"), server.voice.DEFAULT_VOICE)
        self.call("POST", "/api/voice/tts", "t-guest", b'{"text": "hi"}')
        self.assertEqual(self.voices_said[-1], "en_US-amy-medium")      # its own voice
        self.call("POST", "/api/voice/tts", "t-guest",
                  b'{"text": "hi", "voice": "en_US-ryan-medium"}')       # a listen
        self.assertEqual(self.voices_said[-1], "en_US-ryan-medium")
        for bad in (b'{"voice": "en_GB-x"}', b'{"voice": 3}', b'{}', b'{"voice": ["a"]}',
                    b'{"voice": {"a": 1}}'):
            self.assertEqual(self.call("POST", "/api/voice/choice", "t-guest", bad)[0], 400)
        for bad in (b'{"text": "hi", "voice": ["a"]}', b'{"text": "hi", "voice": {"a": 1}}'):
            self.assertEqual(self.call("POST", "/api/voice/tts", "t-guest", bad)[0], 400)
        long_text = json.dumps({"text": "\u00e9" * 2000}).encode()     # over 4 KB as JSON
        self.assertEqual(self.call("POST", "/api/voice/tts", "t-guest", long_text)[0], 200)
        self.assertEqual(self.call("GET", "/api/voice/choice", "nobody")[0], 401)

    def test_an_owner_sets_and_resets_their_weather_place(self):
        server.store.init()
        self.call("POST", "/api/place", "t-owner", b'{"reset": true}')
        self.assertEqual(json.loads(self.call("GET", "/api/place", "t-owner")[1]),
                         {"zip": None, "own": False})
        status, raw = self.call("POST", "/api/place", "t-owner", b'{"zip": "80202"}')
        self.assertEqual((status, json.loads(raw)), (200, {"zip": "80202", "own": True}))
        self.assertEqual(server.store.place("owner.one@x")["zip"], "80202")
        self.assertEqual(self.call("POST", "/api/place", "t-owner", b'{"zip": "1234"}')[0], 400)
        self.assertEqual(self.call("POST", "/api/place", "t-owner", b'{"zip": 80202}')[0], 400)
        self.assertEqual(self.call("POST", "/api/place", "t-owner", b'{"zip": "00000"}')[0], 404)
        self.assertEqual(json.loads(self.call("POST", "/api/place", "t-owner",
                                              b'{"reset": true}')[1])["own"], False)

    def test_every_account_gets_its_own_reminders_for_the_phone(self):
        server.store.init()
        with server.store._lock, server.store._db() as c:
            c.execute("DELETE FROM errands")
        now = server.store.now()

        def add_reminder(owner, text, **from_now):
            at = (now + dt.timedelta(**from_now)).isoformat(timespec="minutes")
            errand = {"kind": "remind", "params": {"at": at, "text": text},
                      "every": 0, "until": at, "note": ""}
            return server.store.add(owner, errand)

        add_reminder("guest", "second", hours=5)
        add_reminder("guest", "first", hours=1)
        rung = add_reminder("guest", "just rung", hours=-1)
        server.store.set_state(rung, server.store.DONE)
        cancelled = add_reminder("guest", "cancelled", hours=2)
        server.store.set_state(cancelled, server.store.CANCELLED)
        add_reminder("guest", "next month", days=30)
        long_ago = add_reminder("guest", "long ago", days=-2)
        server.store.set_state(long_ago, server.store.DONE)
        add_reminder("owner.one@x", "somebody else's", hours=1)

        status, raw = self.call("GET", "/api/reminders", "t-guest")
        self.assertEqual(status, 200)
        got = json.loads(raw)
        self.assertEqual([r["text"] for r in got], ["just rung", "first", "second"])
        self.assertEqual(sorted(got[0]), ["at", "id", "link", "source", "text"])
        self.assertEqual(self.call("GET", "/api/reminders", "nobody")[0], 401)

    def service(self, method, path, form=None, person="guest@x", secret="s3cret"):
        """A call as Kevin's inbox makes it -> (status, answer)."""
        import http.client
        real_secret = server.TRUSTED_SECRET
        server.TRUSTED_SECRET = "s3cret"
        try:
            connection = http.client.HTTPConnection(self.base[7:], timeout=5)
            connection.request(method, path, json.dumps(form),
                               {"X-MCP-Secret": secret, "X-User-Email": person})
            response = connection.getresponse()
            answer = json.loads(response.read())
            connection.close()
        finally:
            server.TRUSTED_SECRET = real_secret
        return response.status, answer

    def test_the_inbox_sets_and_takes_back_reminders(self):
        import datetime as dt
        at = (dt.datetime.now().astimezone() + dt.timedelta(days=200)).isoformat()
        form = {"at": at, "text": "Do you have your tent?", "source": "email"}
        status, answer = self.service("POST", "/api/service/reminders", form)
        self.assertEqual(status, 200)
        reminder = server.store.get(answer["id"])
        self.assertEqual((reminder["owner"], reminder["params"]["source"]), ("guest@x", "email"))
        self.assertIsNone(reminder["params"]["link"])               # an older inbox
        self.assertEqual(server.store.count_live("guest@x"), 0)     # not one they asked for
        self.assertEqual(server.store.count_live("guest@x", by_kevin=True), 1)

        path = "/api/service/reminders/" + answer["id"]
        self.assertEqual(self.service("DELETE", path, person="other@x")[0], 404)
        self.assertEqual(self.service("DELETE", path)[0], 200)
        self.assertEqual(self.service("DELETE", path)[0], 404)
        self.assertEqual(self.service("GET", "/api/service/quiet"), (200, {"from": 22, "to": 7}))

    def test_kevin_can_look_up_where_a_reminder_came_from(self):
        import datetime as dt
        link = "https://mail.example.com/#/email/m_12ab"
        at = server.store.now() + dt.timedelta(days=3)
        form = {"at": at.isoformat(), "text": "Camp", "source": "email", "link": link}
        from_email = self.service("POST", "/api/service/reminders", form, "owner.one@x")[1]["id"]
        form["link"] = "javascript:alert(1)"
        bad_link = self.service("POST", "/api/service/reminders", form, "owner.one@x")[1]["id"]
        self.assertIsNone(server.store.get(bad_link)["params"]["link"])
        line = server._errand_line(server.store.get(from_email), "rang")
        self.assertIn("[rang]", line)
        self.assertIn("From an email. You set it on your own", line)
        self.assertIn(link, line)

        server.store.set_state(from_email, server.store.DONE)
        later = at + dt.timedelta(days=2)
        rang = server.reminders.rang_lately("owner.one@x", later)
        self.assertEqual([errand["id"] for errand in rang], [from_email])
        self.assertEqual(server.reminders.rang_lately("owner.one@x", at + dt.timedelta(days=8)), [])
        asked = {"params": {"at": at.isoformat(), "text": "Bins"}}
        self.assertEqual(server.reminders.origin_for_chat(asked), " The user asked for it.")

    def test_the_service_doors_need_the_secret_and_a_right_form(self):
        for method, path in (("GET", "/api/service/quiet"), ("POST", "/api/service/reminders"),
                             ("DELETE", "/api/service/reminders/e0123456789")):
            self.assertEqual(self.service(method, path, {}, secret="guess")[0], 401)
            self.assertEqual(self.service(method, path, {}, person="")[0], 401)
            self.assertEqual(self.call(method, path, "t-owner")[0], 401)
        for form in (None, [], {}, {"source": "email"}, {"source": "Email!", "text": "x"},
                     {"source": "email", "text": "x", "at": "2020-01-01T10:00"}):
            self.assertEqual(self.service("POST", "/api/service/reminders", form)[0], 400, form)

    def test_a_found_task_goes_from_the_inbox_to_the_person(self):
        server._logins["t-ben"] = ("ben@x", time.time())
        self.addCleanup(server._logins.pop, "t-ben", None)
        # The database file stays between runs, so each run needs a new title.
        form = {"title": "Send form %d" % time.time_ns(), "date": None, "source": "email",
                "written_by": "others"}
        with mock.patch.object(server.tasks, "is_on", lambda: True):
            status, answer = self.service("POST", "/api/service/tasks", form, "ben@x")
        self.assertEqual(status, 200)
        path = "/api/found-tasks/" + answer["id"]
        status, raw = self.call("GET", "/api/found-tasks", "t-ben")
        self.assertEqual(status, 200)
        self.assertIn(answer["id"], [found["id"] for found in json.loads(raw)])
        self.assertEqual(self.call("GET", "/api/found-tasks", "nobody")[0], 401)
        self.assertEqual(self.call("POST", path, "nobody", b'{"keep": true}')[0], 401)
        self.assertEqual(self.call("POST", path, "t-guest", b'{"keep": true}')[0], 404)
        self.assertEqual(self.call("POST", path, "t-ben", b"no")[0], 400)
        self.assertEqual(self.call("POST", path, "t-ben", b'{"keep": false}')[0], 200)
        self.assertEqual(self.service("POST", "/api/service/tasks", form, secret="guess")[0], 401)

    def test_a_person_takes_back_only_their_own_reminder(self):
        at = "2099-01-01T10:00+00:00"
        errand = {"kind": "remind", "params": {"at": at, "text": "x", "source": "email"},
                  "every": 0, "until": at, "note": ""}
        own = server.store.add("guest", errand)
        other = server.store.add("owner.one@x", errand)
        self.assertEqual(self.call("DELETE", "/api/reminders/" + other, "t-guest")[0], 404)
        self.assertEqual(self.call("DELETE", "/api/reminders/" + own, "t-guest")[0], 200)
        self.assertEqual(server.store.get(own)["state"], server.store.CANCELLED)
        self.assertEqual(self.call("DELETE", "/api/reminders/" + own, "nobody")[0], 401)

    def test_any_account_answers_only_its_own_proposal(self):
        self.addCleanup(server._logins.pop, "t-kid", None)
        server._logins["t-kid"] = ("kid@x", time.time())
        expires = server.store.now() + dt.timedelta(hours=1)
        proposal_id = server.store.add_proposal("kid@x", "event_add", {"title": "Vet"}, expires)
        path = "/api/proposals/" + proposal_id

        code, raw = self.call("GET", "/api/proposals", "t-kid")
        self.assertEqual((code, json.loads(raw)[0]["content"]), (200, {"title": "Vet"}))
        self.assertEqual(self.call("GET", path, "t-owner")[0], 404)
        self.assertEqual(self.call("POST", path, "t-owner", b'{"state": "doing"}')[0], 404)
        self.assertEqual(self.call("GET", path, "t-nobody")[0], 401)

        self.assertEqual(self.call("POST", path, "t-kid", b"not json")[0], 409)
        too_long = str(server.MAX_PROPOSAL_BODY + 1)
        self.assertEqual(self.call("POST", path, "t-kid", length=too_long)[0], 413)
        code, raw = self.call("POST", path, "t-kid", b'{"state": "doing"}')
        self.assertEqual((code, json.loads(raw)["state"]), (200, "doing"))

    def test_wrong_quiet_hours_are_refused(self):
        for body in (b'{"from": 24, "to": 7}', b'{"from": -1, "to": 7}', b'{"from": "22", "to": 7}',
                     b'{"from": true, "to": 7}', b'{"to": 7}', b'{"reset": false}', b'{}'):
            self.assertEqual(self.call("POST", "/api/quiet", "t-owner", body)[0], 400, body)

    def test_every_account_may_ask_its_role(self):
        status, raw = self.call("GET", "/api/voice/role", "t-guest")
        self.assertEqual((status, json.loads(raw)), (200, {"parent": False}))
        status, raw = self.call("GET", "/api/voice/role", "t-owner")
        self.assertEqual((status, json.loads(raw)), (200, {"parent": True}))
        self.assertEqual(self.call("GET", "/api/voice/role", "nobody")[0], 401)

    def test_the_locked_phone_door_answers_the_weather_and_never_the_house(self):
        asked_the_house = []
        real_house = server.quick.house
        real_weather = server.worker.weather_now
        server.quick.house = lambda text: asked_the_house.append(text)
        server.worker.weather_now = lambda who: {"temp": 70, "unit": "F", "text": "Sunny"}
        try:
            status, raw = self.call("POST", "/api/quick/weather", "t-owner",
                                    b'{"text": "office lights on"}')
            self.assertEqual((status, json.loads(raw)), (200, {"handled": False}))
            self.assertEqual(asked_the_house, [])
            status, raw = self.call("POST", "/api/quick/weather", "t-owner",
                                    b'{"text": "what is the weather"}')
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(raw)["kind"], "weather")
            self.assertEqual(asked_the_house, [])
            self.assertEqual(self.call("POST", "/api/quick/weather", "nobody", b"{}")[0], 401)
        finally:
            server.quick.house = real_house
            server.worker.weather_now = real_weather

    def test_only_an_open_phone_learns_where_the_weather_is_for(self):
        shown = []
        real = server.worker.weather_card

        def weather_card(who, day, days, show_town):
            shown.append((day, days, show_town))
            return {"text": "It is 18°F.", "form": "{}"}
        server.worker.weather_card = weather_card
        self.addCleanup(setattr, server.worker, "weather_card", real)
        for path in ("/api/quick", "/api/quick/weather"):
            status, raw = self.call("POST", path, "t-owner", b'{"text": "weather"}')
            self.assertEqual((status, json.loads(raw)), (200, {
                "handled": True, "text": "It is 18°F.", "kind": "weather",
                "form": "{}"}))
        self.assertEqual(shown, [("today", 1, True), ("today", 1, False)])

    def test_the_locked_door_uses_the_locked_answers(self):
        real = server.quick.answer_locked
        server.quick.answer_locked = lambda text, now, card: {
            "text": "Turned on the light", "kind": "home", "detail": text, "changed": True}
        ask = b'{"text": "office light on", "clock": true}'
        try:
            status, raw = self.call("POST", "/api/quick/locked", "t-owner", ask)
            self.assertEqual((status, json.loads(raw)), (200, {
                "handled": True, "text": "Turned on the light", "kind": "home"}))
            status, raw = self.call("POST", "/api/quick/locked", "t-guest", ask)
            self.assertEqual((status, json.loads(raw)), (200, {"handled": False}))
            self.assertEqual(self.call("POST", "/api/quick/locked", "nobody", ask)[0], 401)
        finally:
            server.quick.answer_locked = real

    def test_quick_asks_are_for_owners_and_never_sign_a_guest_out(self):
        real = server.quick.answer
        server.quick.answer = lambda text, now, card: (
            {"text": "Done.", "kind": "home", "detail": text, "changed": True} if text == "office lights on" else None)
        try:
            ask = b'{"text": "office lights on"}'
            status, raw = self.call("POST", "/api/quick", "t-owner", ask)
            self.assertEqual((status, json.loads(raw)), (200, {
                "handled": True, "text": "Done.", "kind": "home"}))
            status, raw = self.call("POST", "/api/quick", "t-owner", b'{"text": "a poem"}')
            self.assertEqual((status, json.loads(raw)), (200, {"handled": False}))
            for body in (b'{"text": 5}', b"[1]", b"not json"):
                self.assertEqual(self.call("POST", "/api/quick", "t-owner", body)[0], 200)
            status, raw = self.call("POST", "/api/quick", "t-guest", ask)
            self.assertEqual((status, json.loads(raw)), (200, {"handled": False}))
            self.assertEqual(self.call("POST", "/api/quick", "nobody", ask)[0], 401)
        finally:
            server.quick.answer = real

    def test_a_quick_clock_answer_carries_its_form(self):
        real = server.quick.answer
        form = '{"device": "clock", "do": "timer", "seconds": 60, "label": ""}'
        server.quick.answer = lambda text, now, card: {
            "text": "A 1 minute timer.", "kind": "clock", "detail": text, "form": form}
        try:
            ask = b'{"text": "timer 1 minute", "clock": true}'
            status, raw = self.call("POST", "/api/quick", "t-owner", ask)
            self.assertEqual((status, json.loads(raw)), (200, {
                "handled": True, "text": "A 1 minute timer.", "kind": "clock", "form": form}))
            # An app that does not say it runs clock steps gets the model.
            status, raw = self.call("POST", "/api/quick", "t-owner", b'{"text": "timer 1 minute"}')
            self.assertEqual((status, json.loads(raw)), (200, {"handled": False}))
        finally:
            server.quick.answer = real

    def test_phone_steps_go_only_to_an_app_that_knows_them(self):
        for path in ("/api/quick", "/api/quick/locked"):
            old_app = b'{"text": "turn on the flashlight", "clock": true}'
            new_app = b'{"text": "turn on the flashlight", "clock": true, "phone": true}'
            status, raw = self.call("POST", path, "t-owner", old_app)
            self.assertEqual((status, json.loads(raw)), (200, {"handled": False}))
            status, raw = self.call("POST", path, "t-owner", new_app)
            self.assertEqual((status, json.loads(raw)), (200, {
                "handled": True, "text": "The flashlight is on.", "kind": "phone",
                "form": '{"device": "phone", "do": "flashlight", "value": "on"}'}))

    def test_any_signed_in_account_can_ask_if_kevin_should_think(self):
        real = server.effort.should_think
        server.effort.should_think = lambda text: text != "good morning"
        self.addCleanup(setattr, server.effort, "should_think", real)
        easy = b'{"text": "good morning"}'
        for login in ("t-owner", "t-guest"):
            status, raw = self.call("POST", "/api/effort", login, easy)
            self.assertEqual((status, json.loads(raw)), (200, {"think": False}))
        for body in (b'{"text": "plan my week"}', b"[1]", b"not json"):
            status, raw = self.call("POST", "/api/effort", "t-owner", body)
            self.assertEqual((status, json.loads(raw)), (200, {"think": True}))
        self.assertEqual(self.call("POST", "/api/effort", "nobody", easy)[0], 401)

    def test_kevin_maps_can_ask_for_business_hours(self):
        found = [{"title": "Oak Cafe", "text": "Daily 7-3", "url": "https://oak.example/"}]
        ask = b'{"name": "Oak Cafe", "town": "Ames, IA"}'
        with mock.patch.object(server.business, "find_hours", return_value=found) as find:
            status, raw = self.call("POST", "/api/business-hours", "t-guest", ask)
            self.assertEqual((status, json.loads(raw)), (200, {"results": found}))
            find.assert_called_with(("Oak Cafe", "Ames, IA"), "guest")
            self.assertEqual(self.call("POST", "/api/business-hours", "t-guest", b"[1]")[0], 400)
            self.assertEqual(self.call("POST", "/api/business-hours", "nobody", ask)[0], 401)
        # Without a web guard there is no search.
        self.assertEqual(self.call("POST", "/api/business-hours", "t-guest", ask)[0], 502)

    def test_any_signed_in_account_can_send_a_debug_log(self):
        log = b'{"app": "Kevin Texts", "log": "Errors\\nNone"}'
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(server.debug_logs, "FOLDER", folder):
                self.assertEqual(self.call("POST", "/api/debug-logs", "t-guest", log)[0], 200)
                self.assertEqual(self.call("POST", "/api/debug-logs", "nobody", log)[0], 401)
                for body in (b"[1]", b"not json", b'{"app": "Kevin Texts"}', b""):
                    self.assertEqual(
                        self.call("POST", "/api/debug-logs", "t-guest", body)[0], 400)
                too_long = server.debug_logs.MAX_BODY + 1
                self.assertEqual(
                    self.call("POST", "/api/debug-logs", "t-guest", length=too_long)[0], 413)
                self.assertEqual(len(os.listdir(folder)), 1)
            in_the_way = os.path.join(folder, "a-file")
            with open(in_the_way, "w", encoding="utf-8"):
                pass
            with mock.patch.object(server.debug_logs, "FOLDER", in_the_way):
                self.assertEqual(self.call("POST", "/api/debug-logs", "t-guest", log)[0], 500)

    def test_no_login_gets_401_and_a_bad_length_is_harmless(self):
        self.assertEqual(self.call("POST", "/api/voice/tts", "nobody")[0], 401)
        status, _ = self.call("POST", "/api/voice/tts", "t-guest", length=-1)
        self.assertIn(status, (200, 400))


if __name__ == "__main__":
    unittest.main()
