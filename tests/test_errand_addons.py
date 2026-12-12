"""errand-runner/addons.py: a household's own modules answer app doors, add
to what was heard, and add nudges, without changing the image's code. mcp is
stood in by a fake, so the server module loads in CI."""
import http.client
import http.server
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))
os.environ.update(ERRAND_OWNERS="owner.one@x,owner.two@x", CHAT_URL="http://chat",
                  ERRAND_DB=os.path.join(tempfile.mkdtemp(), "addons-test.db"),
                  ERRAND_ADDONS=" home_test_addon , ")


class _MCP:
    def __init__(self, *a, **k):
        self.routes = []

    def tool(self, *a, **k):
        return lambda f: f

    def custom_route(self, path, *a, **k):
        self.routes.append(path)
        return lambda f: f


fake = types.ModuleType("mcp.server.mcpserver")
fake.MCPServer, fake.Context = _MCP, object
for name in ("mcp", "mcp.server"):
    sys.modules.setdefault(name, types.ModuleType(name))
sys.modules["mcp.server.mcpserver"] = fake


def make_test_addon():
    """A small add-on like a household would write, as a module."""
    addon = types.ModuleType("home_test_addon")

    def setup(mcp):
        mcp.custom_route("/home-log", methods=["POST"])

    def api_get(api, path):
        if path == "/api/voice/role":
            api._send(200, {"parent": False, "voices": True})
            return True
        if path != "/api/home/hello":
            return False
        account = api._account()
        if account:
            api._send(200, {"hello": account})
        return True

    def api_post(api, path, size):
        if path != "/api/home/echo":
            return False
        api._send(200, {"size": size})
        return True

    def heard(account, audio):
        return {"speaker": "Sam"} if account == "family@x" else {}

    def nudge_candidates(now, ask):
        return [{"key": "wall|dentist", "text": "Dentist at 9", "rank": 1,
                 "for": {"owner.two@x"}}]

    addon.setup = setup
    addon.api_get = api_get
    addon.api_post = api_post
    addon.heard = heard
    addon.nudge_candidates = nudge_candidates
    return addon


sys.modules["home_test_addon"] = make_test_addon()

import addons  # noqa: E402
import nudges  # noqa: E402
import server  # noqa: E402


class Loading(unittest.TestCase):
    def test_names_skip_blanks_and_spaces(self):
        self.assertEqual(addons.names(), ["home_test_addon"])

    def test_load_imports_once_and_setup_adds_routes(self):
        first = addons.load()
        self.assertEqual(addons.load(), first)
        self.assertEqual(len(first), 1)
        mcp = _MCP()
        addons.setup(mcp)
        self.assertEqual(mcp.routes, ["/home-log"])

    def test_an_add_on_that_is_missing_stops_the_start(self):
        real = os.environ["ERRAND_ADDONS"]
        saved = list(addons.LOADED)
        self.addCleanup(os.environ.__setitem__, "ERRAND_ADDONS", real)
        self.addCleanup(addons.LOADED.extend, saved)
        os.environ["ERRAND_ADDONS"] = "no_such_addon_here"
        addons.LOADED.clear()
        with self.assertRaises(ImportError):
            addons.load()
        addons.LOADED.clear()

    def test_a_failing_nudge_source_adds_nothing(self):
        broken = types.ModuleType("broken")
        broken.nudge_candidates = lambda now, ask: 1 / 0
        addons.LOADED.append(broken)
        self.addCleanup(addons.LOADED.remove, broken)
        found = addons.nudge_candidates(None, None)
        self.assertEqual([c["key"] for c in found], ["wall|dentist"])


class Nudges(unittest.TestCase):
    def test_a_candidate_for_some_owners_goes_only_to_them(self):
        found = addons.nudge_candidates(None, None) + [{"key": "everyone"}]
        self.assertEqual([c["key"] for c in nudges.for_owner(found, "owner.one@x")],
                         ["everyone"])
        self.assertEqual([c["key"] for c in nudges.for_owner(found, "owner.two@x")],
                         ["wall|dentist", "everyone"])


class Doors(unittest.TestCase):
    """The add-on's doors over real HTTP, next to the built-in ones."""

    @classmethod
    def setUpClass(cls):
        addons.load()
        cls.real_hear = server.voice.hear
        server.voice.hear = lambda audio: "hello"
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), server.Api)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.address = "127.0.0.1:%d" % cls.httpd.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        server.voice.hear = cls.real_hear

    def setUp(self):
        now = time.time()
        server._logins.update({"t-family": ("family@x", now),
                               "t-owner": ("owner.one@x", now)})

    def call(self, method, path, token, body=b"{}"):
        connection = http.client.HTTPConnection(self.address, timeout=5)
        headers = {"Authorization": "Bearer " + token}
        connection.request(method, path, body=body if method == "POST" else None,
                           headers=headers)
        response = connection.getresponse()
        answer = (response.status, response.read())
        connection.close()
        return answer

    def test_an_add_on_answers_its_own_get_for_any_account(self):
        status, raw = self.call("GET", "/api/home/hello", "t-family")
        self.assertEqual((status, json.loads(raw)), (200, {"hello": "family@x"}))
        self.assertEqual(self.call("GET", "/api/home/hello", "nobody")[0], 401)

    def test_an_add_on_answers_its_own_post(self):
        status, raw = self.call("POST", "/api/home/echo", "t-owner", b"12345")
        self.assertEqual((status, json.loads(raw)), (200, {"size": 5}))

    def test_an_add_on_may_answer_a_built_in_door(self):
        status, raw = self.call("GET", "/api/voice/role", "t-family")
        self.assertEqual((status, json.loads(raw)), (200, {"parent": False, "voices": True}))

    def test_other_doors_are_unchanged(self):
        self.assertEqual(self.call("GET", "/api/errands", "t-family")[0], 401)
        self.assertEqual(self.call("GET", "/api/nothing-here", "t-owner")[0], 404)

    def test_heard_adds_the_add_ons_fields(self):
        status, raw = self.call("POST", "/api/voice/stt", "t-family", b"RIFFsound")
        self.assertEqual((status, json.loads(raw)), (200, {"text": "hello", "speaker": "Sam"}))
        status, raw = self.call("POST", "/api/voice/stt", "t-owner", b"RIFFsound")
        self.assertEqual((status, json.loads(raw)), (200, {"text": "hello"}))


if __name__ == "__main__":
    unittest.main()
