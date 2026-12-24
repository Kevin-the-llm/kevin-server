#!/usr/bin/env python3
"""Shows how well a real model sorts asks into easy and hard (effort.py).

This needs a running Ollama, so it is not a unit test. Run it after a change
to effort.py's instructions or to the chat model:

    EFFORT_MODEL=gemma4:26b OLLAMA_URL=http://localhost:11434 python3 scripts/check-effort.py

"easy but HARD" only costs time. "hard but EASY" can cost a wrong answer.
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "errand-runner"))

import effort  # noqa: E402

CASES = [
    ("EASY", "What is the capital of Australia?"),
    ("EASY", "How long do I boil an egg for a soft yolk?"),
    ("EASY", "How many cups are in a quart?"),
    ("EASY", "What does the word ephemeral mean?"),
    ("EASY", "Tell me a joke about penguins."),
    ("EASY", "Good morning Kevin!"),
    ("EASY", "What's on my calendar tomorrow?"),
    ("EASY", "Add milk to the shopping list"),
    ("EASY", "What is the weather in Chicago on Saturday?"),
    ("EASY", "Who won the most recent Super Bowl?"),
    ("EASY", "take me to the nearest gas station"),
    ("EASY", "set the kitchen lights to blue"),
    ("EASY", "play some christmas music"),
    ("EASY", "how old is tom hanks"),
    ("EASY", "what's a good side dish for ham"),
    ("EASY", "start the dishwasher"),
    ("EASY", "thanks, that helps"),
    ("EASY", "how do you say thank you in spanish"),
    ("EASY", "is the garage door open"),
    ("EASY", "why do cats purr"),
    ("EASY", "remind me to call mom on friday"),
    ("HARD", "What is 17 times 23, minus 48, divided by 7? Give one number."),
    ("HARD", "A recipe for 6 people needs 450 g flour. I cook for 10 and have 700 g. How many grams am I short?"),
    ("HARD", "We leave at 9:40, drive 215 miles at 60 mph and stop twice for 20 minutes. When do we arrive?"),
    ("HARD", "A $240 coat is 30% off, then another 15% off at the till, plus 8% tax. What do I pay?"),
    ("HARD", "Ann is older than Ben. Cid is younger than Ben. Dee is older than Ann. Who is second oldest?"),
    ("HARD", "I have two coins that make 30 cents and one of them is not a nickel. What are they?"),
    ("HARD", "Three switches are outside a closed room with one bulb. I can enter once. How do I find the right switch?"),
    ("HARD", "Is it cheaper to buy 3 packs of 8 for $5.52 each or 2 packs of 12 for $8.40 each?"),
    ("HARD", "If today is Thursday December 24, what day of the week is it 100 days from now?"),
    ("HARD", "Dinner is at 18:00. Turkey needs 3 h 15 min plus 30 min rest, potatoes 50 min, and there is one oven that fits only one dish. When does each go in?"),
    ("HARD", "how many days until my birthday on march 9"),
    ("HARD", "should we refinance at 5.8 percent or wait"),
    ("HARD", "plan a three day trip to denver with two kids"),
    ("HARD", "how much is a 20 percent tip on 64 dollars"),
    ("HARD", "write a python script that renames my photos by date"),
    ("HARD", "look at my calendar and find a free evening for dinner with the neighbors, then add it"),
    ("HARD", "think carefully, is it safe to take ibuprofen with my blood pressure pills"),
    ("HARD", "what about the second one"),
    ("HARD", "compare a heat pump and a gas furnace for our house"),
]


def check(expected, question):
    """Sorts one ask and prints the result. -> (what it got, seconds)"""
    started = time.monotonic()
    got = "HARD" if effort.should_think(question) else "EASY"
    seconds = time.monotonic() - started
    mark = "ok   " if got == expected else "WRONG"
    print("%s expected %s got %s %.2fs %s" % (mark, expected, got, seconds, question))
    return got, seconds


def main():
    """Runs every case and prints the totals."""
    if not effort.enabled():
        sys.exit("Set EFFORT_MODEL first.")
    easy_but_hard = 0
    hard_but_easy = 0
    times = []
    for expected, question in CASES:
        got, seconds = check(expected, question)
        times.append(seconds)
        if expected == "EASY" and got == "HARD":
            easy_but_hard += 1
        if expected == "HARD" and got == "EASY":
            hard_but_easy += 1
    times.sort()
    print("%d asks: %d easy but HARD, %d hard but EASY" % (len(CASES), easy_but_hard, hard_but_easy))
    print("median %.2fs, slowest %.2fs" % (times[len(times) // 2], times[-1]))


if __name__ == "__main__":
    main()
