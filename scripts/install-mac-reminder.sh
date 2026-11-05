#!/usr/bin/env bash
# Installs a macOS launchd job that checks for due problems every day at 8:00
# and shows a notification. Usage: scripts/install-mac-reminder.sh [HH] [MM]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HOUR="${1:-8}"; MIN="${2:-0}"
PY="$ROOT/backend/.venv/bin/python"
[ -x "$PY" ] || { echo "Run scripts/run.sh once first to create the Python environment." >&2; exit 1; }
PLIST="$HOME/Library/LaunchAgents/com.leetcode-reps.remind.plist"
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.leetcode-reps.remind</string>
  <key>ProgramArguments</key><array><string>$PY</string><string>-m</string><string>app.remind</string></array>
  <key>WorkingDirectory</key><string>$ROOT/backend</string>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>$HOUR</integer><key>Minute</key><integer>$MIN</integer></dict>
  <key>StandardOutPath</key><string>/tmp/leetcode-reps-remind.log</string>
  <key>StandardErrorPath</key><string>/tmp/leetcode-reps-remind.log</string>
</dict></plist>
PL
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"
printf 'Daily reminder set for %02d:%02d. Test it now with:\n  cd %s/backend && .venv/bin/python -m app.remind\nRemove it with:\n  launchctl unload %s && rm %s\n' "$HOUR" "$MIN" "$ROOT" "$PLIST" "$PLIST"
