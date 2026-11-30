#!/usr/bin/env python3
"""CLI for the pomodoro timer, event log, and Markdown renderer.

Polybar calls the ``pomodoro.sh`` shim every second; all commands end up here.
"""

from __future__ import annotations

import sys

from pomodoro_lib import (
    import_csv,
    notify,
    prompt_end,
    render_all,
    render_month,
    start,
    stats_data,
    stop,
    tick,
    toggle,
)

import json


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else "tick"
    params = args[1:]

    if command == "tick":
        print(tick())
        return 0
    if command == "toggle":
        toggle()
        return 0
    if command == "stop":
        stop()
        return 0
    if command == "start":
        if len(params) != 2:
            notify("Usage: start <work-minutes> <break-minutes>")
            return 1
        try:
            work, chill = int(params[0]), int(params[1])
        except ValueError:
            work, chill = 0, 0
        if work <= 0 or chill <= 0:
            notify(f"Invalid durations: {params[0]} / {params[1]}")
            return 1
        if start(work, chill) is not None:
            notify(f"Started: {work}m work / {chill}m break", "low")
        return 0
    if command == "prompt-end":
        if len(params) != 2:
            return 1
        prompt_end(params[0], params[1])
        return 0
    if command == "import":
        print(f"Imported {import_csv()} sessions")
        return 0
    if command == "render":
        targets = (
            [render_month(int(params[0]), int(params[1]))]
            if len(params) == 2
            else render_all()
        )
        for target in targets:
            print(target)
        return 0
    if command == "stats":
        print(json.dumps(stats_data(), default=str))
        return 0

    notify(f"Unknown pomodoro command: {command}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
