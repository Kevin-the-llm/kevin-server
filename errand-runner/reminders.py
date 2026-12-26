"""reminders.py -- the reminders a person's phone needs to ring by itself.

The phone reads this list and sets its own alarms, so a reminder rings at its
minute, also when the phone is away from home by then.
"""
import datetime as dt

import store

# The phone asks again long before a week has passed.
AHEAD = dt.timedelta(days=7)
# As long as ntfy keeps a message. A phone that was off still shows these.
BEHIND = dt.timedelta(hours=12)


def for_phone(owner, now):
    """This person's reminders from BEHIND ago to AHEAD, soonest first."""
    found = []
    for errand in store.of(owner, (store.LIVE, store.DONE)):
        if errand["kind"] != "remind":
            continue
        at = dt.datetime.fromisoformat(errand["params"]["at"])
        if now - BEHIND <= at <= now + AHEAD:
            found.append({"id": errand["id"], "at": errand["params"]["at"],
                          "text": errand["params"]["text"]})
    return sorted(found, key=_time_of)


def _time_of(reminder):
    """When it rings, to sort by: the text can hold different time zones."""
    return dt.datetime.fromisoformat(reminder["at"])
