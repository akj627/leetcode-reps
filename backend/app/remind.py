"""Pop a desktop notification if problems are due. Reads the database directly,
so the web app does not need to be running.

    python -m app.remind            # notify if anything is due
    python -m app.remind --open     # ...and open the app in the browser

scripts/install-mac-reminder.sh schedules this daily with launchd.
"""
import platform
import subprocess
import sys
import webbrowser
from datetime import date

from sqlmodel import Session, SQLModel, select

from .db import engine
from .models import Problem

APP_URL = "http://localhost:8000"


def due_problems() -> list[Problem]:
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        return s.exec(select(Problem).where(Problem.due_date <= date.today())).all()


def notify(title: str, body: str) -> None:
    system = platform.system()
    if system == "Darwin":
        safe = body.replace('"', "'")
        subprocess.run(["osascript", "-e", f'display notification "{safe}" with title "{title}" sound name "Glass"'])
    elif system == "Windows":
        ps = (f"[reflection.assembly]::loadwithpartialname('System.Windows.Forms');"
              f"$n=New-Object System.Windows.Forms.NotifyIcon;$n.Icon=[System.Drawing.SystemIcons]::Information;"
              f"$n.Visible=$true;$n.ShowBalloonTip(10000,'{title}','{body}',0)")
        subprocess.run(["powershell", "-NoProfile", "-Command", ps])
    else:
        subprocess.run(["notify-send", title, body])


if __name__ == "__main__":
    due = due_problems()
    if due:
        names = ", ".join(f"#{p.id} {p.title}" for p in due[:3]) + (" …" if len(due) > 3 else "")
        notify("LeetCode Reps", f"{len(due)} due today: {names}")
        if "--open" in sys.argv:
            webbrowser.open(APP_URL)
    print(f"{len(due)} due")
