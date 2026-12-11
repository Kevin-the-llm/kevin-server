"""home-guard: to-do tools only for owner accounts. No network: Home Assistant
is a fake `send`."""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "home-guard"))
os.environ["MCP_TRUSTED_SECRET"] = "s3cret"
os.environ["HOME_OWNERS"] = "owner.one@x,owner.two@x"
os.environ["HA_TOKEN"] = "ha-token"
os.environ["HA_MCP_URL"] = "http://homeassistant.invalid:8123/api/mcp"

import server  # noqa: E402

TOOLS = {"jsonrpc": "2.0", "id": 2, "result": {"tools": [
    {"name": "intent__HassTurnOn"}, {"name": "todo__get_items"},
    {"name": "todo__HassListAddItem"}, {"name": "llm__GetDateTime"}]}}


def hdr(email="guest@example.invalid", secret="s3cret"):
    h = {"content-type": "application/json", "accept": "application/json"}
    if email is not None:
        h["x-user-email"] = email
    if secret is not None:
        h["x-mcp-secret"] = secret
    return h


class FakeHA:
    def __init__(self, answer=TOOLS, ctype="application/json; charset=utf-8", sse=False):
        self.calls = []
        self.answer, self.ctype, self.sse = answer, ctype, sse

    def __call__(self, body, headers):
        self.calls.append((json.loads(body), dict(headers)))
        raw = json.dumps(self.answer)
        if self.sse:
            raw = "event: message\ndata: %s\n\n" % raw
        return 200, {"Content-Type": self.ctype}, raw.encode()


def call(name, i=3):
    return json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                       "params": {"name": name, "arguments": {}}}).encode()


LIST = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).encode()


def names(raw):
    return [t["name"] for t in json.loads(raw)["result"]["tools"]]


class Guard(unittest.TestCase):
    def test_no_secret_reaches_nothing(self):
        for h in (hdr(secret=None), hdr(secret="wrong"), hdr(email="owner.one@x", secret="")):
            ha = FakeHA()
            status, _, _ = server.handle(LIST, h, send=ha)
            self.assertEqual(status, 401)
            self.assertEqual(ha.calls, [])

    def test_an_owner_gets_every_tool(self):
        ha = FakeHA()
        _, _, raw = server.handle(LIST, hdr("Owner.One@X"), send=ha)
        self.assertIn("todo__get_items", names(raw))
        ha = FakeHA()
        server.handle(call("todo__get_items"), hdr("owner.two@x"), send=ha)
        self.assertEqual(ha.calls[0][0]["params"]["name"], "todo__get_items")

    def test_a_guest_account_sees_no_todo_tool(self):
        _, _, raw = server.handle(LIST, hdr("guest@example.invalid"), send=FakeHA())
        self.assertEqual(names(raw), ["intent__HassTurnOn", "llm__GetDateTime"])

    def test_an_event_stream_answer_is_filtered_too(self):
        ha = FakeHA(ctype="text/event-stream", sse=True)
        _, _, raw = server.handle(LIST, hdr(), send=ha)
        data = [ln[5:] for ln in raw.decode().split("\n") if ln.startswith("data:")]
        self.assertEqual(names(data[0]), ["intent__HassTurnOn", "llm__GetDateTime"])

    def test_a_todo_call_is_refused_here(self):
        for name in ("todo__get_items", "todo__HassListAddItem",
                     "todo__HassListCompleteItem", "todo__HassListRemoveItem",
                     "HassListAddItem", "todo_get_items",
                     "HassShoppingListAddItem", "intent__HassShoppingListCompleteItem"):
            ha = FakeHA()
            status, _, raw = server.handle(call(name, 7), hdr(), send=ha)
            self.assertEqual(ha.calls, [], name)
            out = json.loads(raw)
            self.assertEqual((status, out["id"]), (200, 7))
            self.assertTrue(out["result"]["isError"])
            self.assertIn("Not allowed", out["result"]["content"][0]["text"])

    def test_other_calls_pass_for_everyone(self):
        ha = FakeHA(answer={"jsonrpc": "2.0", "id": 3, "result": {"content": []}})
        status, _, _ = server.handle(call("intent__HassTurnOn"), hdr(), send=ha)
        self.assertEqual(status, 200)
        self.assertEqual(len(ha.calls), 1)

    def test_a_batch_or_junk_is_refused_for_non_owners(self):
        batch = json.dumps([json.loads(call("todo__get_items"))]).encode()
        for body in (batch, b"not json", b"[]"):
            ha = FakeHA()
            status, _, _ = server.handle(body, hdr(), send=ha)
            self.assertEqual(status, 400)
            self.assertEqual(ha.calls, [])

    def test_no_email_is_not_an_owner(self):
        _, _, raw = server.handle(LIST, hdr(email=None), send=FakeHA())
        self.assertNotIn("todo__get_items", names(raw))

    def test_ha_gets_its_token_and_not_ours(self):
        sent = []

        class Answer:
            status, headers = 200, {"Content-Type": "application/json"}

            def read(self):
                return b"{}"

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        real = server.urllib.request.urlopen
        server.urllib.request.urlopen = lambda req, timeout=None: sent.append(req) or Answer()
        try:
            h = dict(hdr("owner.one@x"), **{"mcp-session-id": "abc"})
            server.forward(LIST, h)
        finally:
            server.urllib.request.urlopen = real
        got = {k.lower(): v for k, v in sent[0].header_items()}
        self.assertEqual(got["authorization"], "Bearer ha-token")
        self.assertEqual(got["mcp-session-id"], "abc")
        self.assertNotIn("x-mcp-secret", got)
        self.assertNotIn("x-user-email", got)
        self.assertEqual(sent[0].full_url, server.HA_URL)

    def test_ha_down_is_a_502_not_a_hang_up(self):
        real = server.urllib.request.urlopen

        def down(req, timeout=None):
            raise server.urllib.error.URLError("refused")
        server.urllib.request.urlopen = down
        try:
            status, _, raw = server.forward(LIST, hdr("owner.one@x"))
        finally:
            server.urllib.request.urlopen = real
        self.assertEqual(status, 502)
        self.assertIn("did not answer", json.loads(raw)["error"])

    def test_odd_shapes_are_refused_or_passed_safely(self):
        bad = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                          "params": ["todo__get_items"]}).encode()
        ha = FakeHA()
        status, _, _ = server.handle(bad, hdr(), send=ha)
        self.assertEqual((status, ha.calls), (400, []))
        for answer in ({"jsonrpc": "2.0", "id": 2, "result": ["x"]},
                       {"jsonrpc": "2.0", "id": 2, "result": {"tools": ["x", None]}}):
            status, _, raw = server.handle(LIST, hdr(), send=FakeHA(answer=answer))
            self.assertEqual(status, 200)
            json.loads(raw)

    def test_owner_key_matches_the_other_servers(self):
        self.assertEqual(server.owner_key(" Owner.One+x@Example.invalid "),
                         "owner.one+x@example.invalid")
        for not_an_address in ("", "owner-one", "a@b@c", "@x", "a@", "a b@x"):
            self.assertEqual(server.owner_key(not_an_address), "", not_an_address)

    def test_the_same_name_at_another_domain_is_not_an_owner(self):
        ha = FakeHA()
        _, _, raw = server.handle(LIST, hdr("owner.one@other.example"), send=ha)
        self.assertNotIn("todo__get_items", names(raw))


if __name__ == "__main__":
    unittest.main()
