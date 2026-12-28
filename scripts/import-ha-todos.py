#!/usr/bin/env python3
"""Copies the open items of Kevin's Home Assistant to-do list into Kevin Tasks.

For the day that a home starts with Kevin Tasks. Each item goes on top of one
person's default list. Nothing is removed from Home Assistant. A second run within
a week adds nothing twice.

It runs inside the errand runner, which has the addresses and secrets for both:

    kubectl exec -i deploy/errand-runner -- python - alex@example.com < scripts/import-ha-todos.py
"""
import datetime as dt
import sys
import uuid

# The errand runner's own files. Its container starts in their folder.
import ha
import tasks


def read_fields(item):
    """Returns a Home Assistant item as the fields of a task."""
    fields = {"title": " ".join(str(item.get("summary") or "").split())}
    if item.get("description"):
        fields["notes"] = str(item["description"])
    due = str(item.get("due") or "")
    if not due:
        return fields
    if "T" not in due:
        fields["date"] = due
        return fields
    # Home Assistant and the errand runner are in the same time zone.
    due_at = dt.datetime.fromisoformat(due)
    if due_at.tzinfo is not None:
        due_at = due_at.astimezone()
    fields["date"] = due_at.strftime("%Y-%m-%d")
    fields["time"] = due_at.strftime("%H:%M")
    return fields


def name_call(person, item):
    """Returns the key of an item. It is the same in each run."""
    item_id = item.get("uid") or item.get("summary")
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "ha-todo:%s:%s" % (person, item_id)))


def copy_items(person):
    """Adds each open item. Returns (how many were added, the numbers of the others)."""
    added_count = 0
    failed_numbers = []
    # The last one first, because each goes on top of the list.
    numbered_items = list(enumerate(ha.open_items(), start=1))
    for number, item in reversed(numbered_items):
        try:
            tasks.add_once(person, read_fields(item), name_call(person, item))
        except tasks.Missing:
            raise
        except (tasks.Unavailable, ValueError):
            failed_numbers.append(number)
            continue
        added_count += 1
    return added_count, sorted(failed_numbers)


def main(arguments):
    """Returns the exit code."""
    if len(arguments) != 1 or "@" not in arguments[0]:
        print("Give the address of the person who gets the to-dos.")
        return 2
    if not tasks.is_on():
        print("TASKS_URL and MCP_TRUSTED_SECRET must be set.")
        return 2
    try:
        added_count, failed_numbers = copy_items(arguments[0])
    except (ha.Unavailable, tasks.Unavailable) as error:
        print(error)
        return 1
    print("%d to-dos are in Kevin Tasks." % added_count)
    if failed_numbers:
        numbers = ", ".join(str(number) for number in failed_numbers)
        print("Not copied, counted from the top of the list: %s" % numbers)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
