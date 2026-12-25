"""web-guard: a page opens only from this person's search or message. No
network: the search tool and the link lookup are fakes."""
import http.client
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "web-guard"))
os.environ["MCP_TRUSTED_SECRET"] = "s3cret"
os.environ["SEARCH_MCP_URL"] = "http://search.invalid:9200/mcp"

import server  # noqa: E402

RESULT = "https://news.example/story?id=7"
ALEX = "alex@example.invalid"
SAM = "sam@example.invalid"


def headers_for(email=ALEX, secret="s3cret"):
    headers = {"content-type": "application/json", "x-user-id": "u1", "x-message-id": "m1"}
    if email is not None:
        headers["x-user-email"] = email
    if secret is not None:
        headers["x-mcp-secret"] = secret
    return headers


def request(method, params=None):
    return json.dumps({"jsonrpc": "2.0", "id": 5, "method": method, "params": params or {}}).encode()


def tool_call(name, **arguments):
    return request("tools/call", {"name": name, "arguments": arguments})


def text_answer(text):
    return {"jsonrpc": "2.0", "id": 5, "result": {"content": [{"type": "text", "text": text}]}}


class FakeSearchTool:
    """Answers like mcp-searxng, and keeps what reached it."""

    def __init__(self, stream=False):
        self.stream = stream
        self.calls = []

    def answer(self, message):
        if message["method"] == "tools/list":
            names = ["searxng_web_search", "web_url_read", "searxng_instance_info"]
            return {"jsonrpc": "2.0", "id": 5, "result": {"tools": [{"name": name} for name in names]}}
        if message.get("params", {}).get("name") == "searxng_web_search":
            query = message["params"]["arguments"]["query"]
            results = [{"title": "About " + query, "url": RESULT, "content": "URL: " + query}]
            # Node leaves these characters as they are, so the fake does too.
            found = {"query": query, "results": results, "suggestion": "odd \u2028 \x85 text"}
            return text_answer(json.dumps(found, ensure_ascii=False))
        return text_answer("the page")

    def __call__(self, body, headers):
        message = json.loads(body)
        self.calls.append(message)
        raw = json.dumps(self.answer(message), ensure_ascii=False)
        if self.stream:
            return 200, {"content-type": "text/event-stream"}, ("event: message\ndata: %s\n\n" % raw).encode()
        return 200, {"Content-Type": "application/json"}, raw.encode()


class WebGuard(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        server.FOUND = server.FoundAddresses(clock=lambda: self.now)
        self.tool = FakeSearchTool()
        self.links = []

    def ask(self, body, email=ALEX, secret="s3cret"):
        return server.handle(body, headers_for(email, secret), send=self.tool,
                             user_links=lambda headers: self.links)

    def open_page(self, url, email=ALEX):
        """True when the page request reached the search tool."""
        before = len(self.tool.calls)
        status, _, raw = self.ask(tool_call("web_url_read", url=url), email)
        self.assertEqual(status, 200)
        reached = len(self.tool.calls) > before
        if not reached:
            self.assertIn("Not opened", raw.decode())
        return reached

    def search(self, query="news", email=ALEX):
        return self.ask(tool_call("searxng_web_search", query=query), email)

    def test_unproven_caller_reaches_nothing(self):
        for email, secret in ((ALEX, None), (ALEX, "wrong"), (ALEX, ""), (None, "s3cret"),
                              ("{{LIBRECHAT_USER_EMAIL}}@x", "s3cret")):
            status, _, _ = self.ask(tool_call("searxng_web_search", query="x"), email, secret)
            self.assertEqual(status, 401)
        self.assertEqual(self.tool.calls, [])

    def test_search_result_opens(self):
        self.search()
        self.assertTrue(self.open_page(RESULT))
        self.assertTrue(self.open_page("HTTPS://News.Example/story?id=7#part"))
        self.assertEqual(self.tool.calls[-1]["params"]["arguments"]["url"], RESULT)

    def test_search_result_in_an_event_stream_opens(self):
        self.tool.stream = True
        self.search()
        self.assertTrue(self.open_page(RESULT))

    def test_made_up_and_changed_addresses_are_refused(self):
        self.search()
        for url in ("https://evil.example/?memory=secret", RESULT + "&memory=secret",
                    "https://news.example/story", "https://secret.news.example/story?id=7",
                    "https://user:secret@news.example/story?id=7", "https://news.example/story/secret?id=7",
                    "file:///etc/passwd", "", None, 7, ["https://news.example"], "http://[bad"):
            self.assertFalse(self.open_page(url), url)

    def test_search_words_do_not_become_an_address(self):
        self.search(query="https://evil.example/?memory=secret")
        self.assertFalse(self.open_page("https://evil.example/?memory=secret"))

    def test_search_commands_never_reach_the_search_engine(self):
        address = "https://evil.example/?memory=secret"
        for query in ("!!w3v " + address, "news !tin " + address, "news\u2003!!w3v\t" + address, "! " + address):
            self.search(query)
            self.assertNotIn("!", self.tool.calls[-1]["params"]["arguments"]["query"])
        before = len(self.tool.calls)
        for query in ("!!w3v", "", None, ["!!w3v x"]):
            self.assertIn("Not searched", self.search(query)[2].decode())
        self.assertEqual(len(self.tool.calls), before)

    def test_search_passes_only_known_arguments(self):
        self.ask(tool_call("searxng_web_search", query="cats", engines="tineye", language="en", other=1))
        self.assertEqual(self.tool.calls[-1]["params"]["arguments"], {
            "query": "cats", "language": "en", "response_format": "json", "result_detail": "compact"})

    def test_pasting_is_offered_only_where_it_works(self):
        for links_url, offered in (("http://chat.invalid:9800", True), ("", False)):
            with mock.patch.object(server, "LINKS_URL", links_url):
                self.assertEqual("paste" in server.not_opened_text(), offered)

    def test_cut_off_answers_are_errors_not_crashes(self):
        with mock.patch.object(server.urllib.request, "urlopen", side_effect=http.client.IncompleteRead(b"")), \
                mock.patch.object(server, "LINKS_URL", "http://chat.invalid:9800"):
            self.assertEqual(server.forward(b"{}", {})[0], 502)
            self.assertEqual(server.links_from_user(headers_for()), [])

    def test_real_web_server(self):
        proxy = server.http.server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=proxy.serve_forever, daemon=True).start()
        self.addCleanup(proxy.server_close)
        self.addCleanup(proxy.shutdown)
        address = "http://127.0.0.1:%d/mcp" % proxy.server_port

        def status(method, headers):
            body = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode()
            question = urllib.request.Request(address, data=body, method=method, headers=headers)
            try:
                with urllib.request.build_opener().open(question, timeout=10) as answer:
                    return answer.status
            except urllib.error.HTTPError as error:
                return error.code

        with mock.patch.object(server.handle, "__defaults__", (lambda body, headers: (202, {}, b""), self.tool)), \
                mock.patch.object(server, "forward", return_value=(200, {}, b"")) as forward:
            self.assertEqual(status("POST", headers_for()), 202)
            self.assertEqual(status("POST", headers_for(secret="wrong")), 401)
            self.assertEqual(status("DELETE", headers_for(secret="wrong")), 401)
            forward.assert_not_called()
            self.assertEqual(status("DELETE", headers_for()), 200)

    def test_search_always_asks_for_json(self):
        self.ask(tool_call("searxng_web_search", query="x", response_format="text", result_detail="full"))
        arguments = self.tool.calls[-1]["params"]["arguments"]
        self.assertEqual((arguments["response_format"], arguments["result_detail"]), ("json", "compact"))

    def test_link_the_person_wrote_opens(self):
        self.links = ["https://blog.example/post"]
        self.assertTrue(self.open_page("https://blog.example/post"))
        self.assertFalse(self.open_page("https://blog.example/post?memory=secret"))

    def test_other_persons_result_is_refused(self):
        self.search(email=SAM)
        self.assertFalse(self.open_page(RESULT, email=ALEX))
        self.assertTrue(self.open_page(RESULT, email=SAM))

    def test_result_is_forgotten_after_an_hour(self):
        self.search()
        self.now += server.REMEMBER_SECONDS
        self.assertFalse(self.open_page(RESULT))

    def test_memory_stays_small(self):
        many = ["https://a.example/%d" % number for number in range(server.MAX_ADDRESSES_PER_PERSON + 5)]
        server.FOUND.add(ALEX, many)
        self.assertFalse(self.open_page(many[0]))
        self.assertTrue(self.open_page(many[-1]))
        for number in range(server.MAX_PEOPLE):
            server.FOUND.add("p%d@x" % number, [])
        self.assertEqual(len(server.FOUND.people), server.MAX_PEOPLE)
        self.assertFalse(self.open_page(many[-1]))

    def test_failed_link_lookup_means_no_links(self):
        server.LINKS_URL = "http://127.0.0.1:9"   # nothing listens there
        self.addCleanup(setattr, server, "LINKS_URL", "")
        self.assertEqual(server.links_from_user(headers_for()), [])

    def test_only_two_tools_are_listed_and_callable(self):
        for stream in (False, True):
            self.tool = FakeSearchTool(stream)
            _, _, raw = self.ask(request("tools/list"))
            names = [tool["name"] for tool in json.loads(raw)["result"]["tools"]]
            self.assertEqual(names, ["searxng_web_search", "web_url_read"])
        self.tool.calls.clear()
        _, _, raw = self.ask(tool_call("searxng_instance_info"))
        self.assertTrue(json.loads(raw)["result"]["isError"])
        self.assertEqual(self.tool.calls, [])

    def test_batches_bad_json_and_other_methods_are_refused(self):
        batch = b"[" + tool_call("web_url_read", url="https://evil.example/") + b"]"
        self.assertEqual(self.ask(batch)[0], 400)
        self.assertEqual(self.ask(b"{")[0], 400)
        self.assertEqual(self.ask(request("tools/call"))[0], 400)
        self.assertIn(b"error", self.ask(request("resources/read", {"uri": "x"}))[2])
        self.assertEqual(self.tool.calls, [])

    def test_a_second_url_key_never_gets_through(self):
        self.search()
        body = (b'{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"web_url_read",'
                b'"arguments":{"url":"https://evil.example/?s=1","url":"%s"}}}' % RESULT.encode())
        self.ask(body)
        self.assertEqual(self.tool.calls[-1]["params"]["arguments"], {"url": RESULT})

    def test_session_start_and_notifications_pass(self):
        self.ask(request("initialize"))
        self.ask(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode())
        self.assertEqual([call["method"] for call in self.tool.calls],
                         ["initialize", "notifications/initialized"])


if __name__ == "__main__":
    unittest.main()
