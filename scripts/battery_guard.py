#!/usr/bin/env python3
"""Headless waybar module: low-battery notification and RAM-preserving suspend.

Waybar's built-in `battery` module can colour itself by charge level, but it has
no hook for running a command when the level crosses a threshold. This module
is that hook. It runs on an interval, stays invisible, and only acts while the
battery is actually discharging:

    < LOW       one `notify-send` ("plug in soon")
    < CRITICAL  urgent notification, short pause, then `systemctl suspend`

Suspend (not hibernate/poweroff) keeps the session in RAM, so every process is
still there when the machine wakes up. A cooldown after suspending stops an
immediate re-suspend loop if you resume while still unplugged. Plugging in --
or climbing back above LOW -- re-arms both alerts.

`BATTERY_GUARD_ROOT` and `BATTERY_GUARD_STATE` can be overridden to test against
a fake battery and state file without touching the real ones.
"""
import glob
import json
import os
import subprocess
import sys
import time

POWER_SUPPLY = os.environ.get("BATTERY_GUARD_ROOT", "/sys/class/power_supply")
STATE_FILE = os.environ.get(
    "BATTERY_GUARD_STATE",
    os.path.join(os.path.expanduser("~"), ".cache", "waybar", "battery_guard.json"),
)

LOW = 20       # notify below this percentage
CRITICAL = 5   # suspend below this percentage
SUSPEND_COOLDOWN = 15 * 60  # seconds to wait before suspending again

DISCHARGING = ("Discharging", "Empty")


def read_battery():
    """Return (worst charge percent, is_discharging), or (None, False) if none."""
    percent = None
    discharging = False
    for path in sorted(glob.glob(os.path.join(POWER_SUPPLY, "BAT*"))):
        try:
            with open(os.path.join(path, "capacity")) as f:
                cap = int(f.read().strip())
        except (OSError, ValueError):
            continue

        if percent is None or cap < percent:
            percent = cap

        try:
            with open(os.path.join(path, "status")) as f:
                status = f.read().strip()
        except OSError:
            status = ""
        if status in DISCHARGING:
            discharging = True

    return percent, discharging


def load_state():
    try:
        with open(STATE_FILE) as f:
            data = json.load(f)
        return {
            "notified": bool(data.get("notified", False)),
            "last_suspend": float(data.get("last_suspend", 0.0)),
        }
    except (OSError, ValueError, TypeError):
        return {"notified": False, "last_suspend": 0.0}


def save_state(state):
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        with open(STATE_FILE, "w") as f:
            json.dump(state, f)
    except OSError:
        pass


def notify(summary, body):
    try:
        subprocess.run(
            ["notify-send", "-u", "critical", "-t", "10000", summary, body],
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def emit():
    """Waybar custom modules with return-type json read stdout."""
    print(json.dumps({"text": ""}), flush=True)


def main():
    state = load_state()
    percent, discharging = read_battery()

    # No battery, or on AC: reset the alerts so the next discharge starts fresh.
    if percent is None or not discharging:
        if state["notified"] or state["last_suspend"]:
            save_state({"notified": False, "last_suspend": 0.0})
        emit()
        return 0

    if percent >= LOW:
        if state["notified"]:
            state["notified"] = False
            save_state(state)
        emit()
        return 0

    if not state["notified"]:
        notify("Battery low", "Battery at {}% \u2014 plug in soon.".format(percent))
        state["notified"] = True

    if percent < CRITICAL and time.time() - state["last_suspend"] >= SUSPEND_COOLDOWN:
        notify(
            "Battery critically low",
            "Battery at {}% \u2014 suspending to RAM to keep your work.".format(percent),
        )
        state["last_suspend"] = time.time()
        save_state(state)

        # Give dunst a moment to show the warning before the screen goes down.
        time.sleep(3)
        try:
            subprocess.run(["systemctl", "suspend"], check=False, timeout=15)
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        save_state(state)

    emit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
