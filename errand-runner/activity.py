"""activity.py -- what the app shows of the things Kevin did, each with its link.

A reminder that rang links to what Kevin read. A to-do that he added links to
itself in Kevin Tasks.
"""
import os
import re

import discovery
import found_in
import store

# Kevin Tasks makes its ids from these.
TASK_ID = re.compile(r"[\w-]+", re.ASCII)


def for_app(owner):
    """This person's activity, newest first."""
    return [{**row, **_origin_of(row)} for row in store.activity(owner)]


def _origin_of(row):
    """The source and the link of one row, as far as it has them."""
    if row["what"] == "todo-added":
        return {"source": None, "link": _link_to_task(row["errand"])}
    if row["what"] == "fired":
        errand = store.get(row["errand"])
        if errand is not None and errand["kind"] == "remind":
            return found_in.of_reminder(errand)
    return {"source": None, "link": None}


def _link_to_task(task_id):
    """The address of a to-do in Kevin Tasks. One in Home Assistant has no id."""
    website = discovery.clean_address(os.environ.get("KEVIN_TASKS_URL", ""))
    if website is None or not task_id or not TASK_ID.fullmatch(task_id):
        return None
    return "%s/#/task/%s" % (website, task_id)
