"""business -- what the web says about the opening hours of one business.

Kevin Maps knows where people go, so it has no way to the internet. It asks
here instead, and only a business's name and town go out: never where the
person is, and never words of their own. The search goes through the web guard,
like every search of the chat.
"""
import json
import os
import re

import worker

WEB_GUARD_URL = os.environ.get("WEB_GUARD_URL", "")   # like http://web-guard:9210/mcp
SEARCH_TOOL = "searxng_web_search"
MAX_NAME = 100
MAX_TOWN = 60
MOST_RESULTS = 5
MAX_TEXT = 600


def one_line(text, longest):
    """The text on one line, without marks that a search engine reads as a
    command. "" when it is no text."""
    if not isinstance(text, str):
        return ""
    words = re.sub(r"[\x00-\x1f\x7f\"!:]+", " ", text).split()
    return " ".join(words)[:longest]


def read_question(body):
    """(name, town) from the caller's JSON, or None when it is wrong."""
    if not isinstance(body, dict):
        return None
    name = one_line(body.get("name"), MAX_NAME)
    town = one_line(body.get("town"), MAX_TOWN)
    return (name, town) if name and town else None


def find_hours(question, account):
    """The first few results: a title, a short text and the address of each.

    Raises OSError or ValueError when the search can't be asked."""
    if not WEB_GUARD_URL:
        raise ValueError("no web search is set up")
    name, town = question
    headers = {"X-MCP-Secret": os.environ.get("MCP_TRUSTED_SECRET", ""),
               "X-User-Email": account}
    answer = worker.mcp_text(WEB_GUARD_URL, SEARCH_TOOL, headers, {
        "query": "%s %s opening hours" % (name, town), "num_results": MOST_RESULTS})
    return read_results(answer)


def read_results(answer):
    """The results in the search tool's JSON. None found is told in plain words,
    which is no JSON."""
    try:
        items = json.loads(answer)["results"]
    except (ValueError, KeyError, TypeError):
        return []
    if not isinstance(items, list):
        return []
    results = []
    for item in items[:MOST_RESULTS]:
        if not isinstance(item, dict):
            continue
        address = str(item.get("url") or "")
        if address.startswith(("https://", "http://")):
            results.append({"title": str(item.get("title") or "")[:MAX_TEXT],
                            "text": str(item.get("content") or "")[:MAX_TEXT],
                            "url": address})
    return results
