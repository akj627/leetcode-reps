"""Fixed-step spaced repetition.

Each question sits on a step of the ladder below. A rating moves it along the
ladder and the step decides how many days until it is due again.

    Again -> back to step 0 (see it tomorrow)
    Hard  -> stay on the current step
    Good  -> one step up
    Easy  -> two steps up

A question you have never reviewed starts at step -1, so a first "Good" puts it
on step 0 (tomorrow), which is the standard first review.
"""
from datetime import date, timedelta

STEPS_DAYS = [1, 3, 7, 14, 30, 60, 120]
RATINGS = ("again", "hard", "good", "easy")


def next_step(step: int, rating: str) -> int:
    if rating not in RATINGS:
        raise ValueError(f"rating must be one of {RATINGS}")
    if rating == "again":
        new = 0
    elif rating == "hard":
        new = max(step, 0)
    elif rating == "good":
        new = step + 1
    else:  # easy
        new = step + 2
    return min(max(new, 0), len(STEPS_DAYS) - 1)


def schedule(step: int, rating: str, today: date) -> tuple[int, date]:
    """Return (new_step, due_date) for a rating given today."""
    new = next_step(step, rating)
    return new, today + timedelta(days=STEPS_DAYS[new])
