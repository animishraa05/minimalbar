#!/usr/bin/env python3
"""Deterministic pomodoro core: event log, timer state, prompts, markdown.

The event log in ``~/.local/share/pomodoro/events.jsonl`` is the single source
of truth. State, the Markdown monthly files, and the stats TUI are all derived
from it. Every path is overridable through environment variables so tests can
run in complete isolation from the live timer.
"""

from __future__ import annotations

import csv
import datetime as dt
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator, Sequence

NAMESPACE = uuid.UUID("6b7f4c1e-2a3d-4f5b-8c9d-0e1f2a3b4c5d")
DEFAULT_WORK = 40
DEFAULT_CHILL = 20
SOUND_FILE = "/home/ani/go/pkg/mod/github.com/gdamore/tcell/v2@v2.8.1/webfiles/beep.wav"
RASI = "/home/ani/.config/rofi/pomodoro_menu.rasi"

END_EVENTS = {"session_completed", "session_stopped", "session_superseded"}
UNLABELED = "unlabeled"


# ── paths ───────────────────────────────────────────────────────────────────


def paths() -> SimpleNamespace:
    """Resolve all runtime paths, honouring test overrides."""
    state_dir = Path(os.environ.get("POMODORO_STATE_DIR", "/tmp"))
    data_dir = Path(
        os.environ.get("POMODORO_DATA_DIR", str(Path.home() / ".local/share/pomodoro"))
    )
    md_dir = Path(
        os.environ.get(
            "POMODORO_MD_DIR",
            str(Path.home() / "blog/content/Private/Pomodoro"),
        )
    )
    csv_path = Path(
        os.environ.get(
            "POMODORO_LOG_FILE",
            str(Path.home() / ".local/share/pomodoro_history.csv"),
        )
    )
    return SimpleNamespace(
        state_dir=state_dir,
        state_path=state_dir / "polybar_pomodoro_state_v2.json",
        state_lock=state_dir / "polybar_pomodoro_state_v2.lock",
        data_dir=data_dir,
        events=data_dir / "events.jsonl",
        events_lock=data_dir / "events.lock",
        prompt_marker=data_dir / "prompt_pending",
        md_dir=md_dir,
        csv=csv_path,
    )


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    """Serialize writers with an flock; works on local filesystems."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


# ── event log ───────────────────────────────────────────────────────────────


def append_event(
    event_type: str,
    session_id: str,
    payload: dict[str, Any],
    *,
    ts: str | None = None,
) -> dict[str, Any]:
    """Append one immutable event and return it."""
    p = paths()
    event = {
        "ts": ts or _now_iso(),
        "session_id": session_id,
        "type": event_type,
        "payload": payload,
    }
    with _locked(p.events_lock):
        p.data_dir.mkdir(parents=True, exist_ok=True)
        seq = 0
        if p.events.exists():
            for line in p.events.read_text().splitlines():
                if line.strip():
                    seq = max(seq, int(json.loads(line).get("seq", 0)))
        event = {"seq": seq + 1, **event}
        with open(p.events, "a") as handle:
            handle.write(json.dumps(event, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    return event


def load_events() -> list[dict[str, Any]]:
    """Read all events in append order; ignore corrupt trailing lines."""
    path = paths().events
    if not path.exists():
        return []
    events = []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def new_session_id(start_iso: str, topic: str, source: str) -> str:
    """Stable UUID from the facts that define a session start."""
    key = f"{start_iso}|{topic}|{source}"
    return str(uuid.uuid5(NAMESPACE, key))


def _as_datetime(value: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


def derive_sessions(events: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fold the event stream into completed work sessions."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        sid = event.get("session_id", "")
        if sid:
            grouped.setdefault(sid, []).append(event)

    sessions: list[dict[str, Any]] = []
    for sid, group in grouped.items():
        start_event = next((e for e in group if e["type"] == "session_started"), None)
        import_event = next((e for e in group if e["type"] == "session_imported"), None)
        if start_event is None and import_event is None:
            continue

        if import_event is not None:
            payload = import_event["payload"]
            end = _as_datetime(payload["end_ts"])
            duration_s = int(payload["duration_s"])
            start = end - dt.timedelta(seconds=duration_s)
            topic = payload.get("topic", UNLABELED)
            note = payload.get("note", "")
            status = "imported"
            source = payload.get("source", "csv_import")
        else:
            payload = start_event["payload"]  # type: ignore[index]
            start = _as_datetime(payload["ts"])
            topic = payload.get("topic", UNLABELED)
            source = payload.get("source", "cli")
            end_event = next((e for e in group if e["type"] in END_EVENTS), None)
            if end_event is None:
                continue
            end_payload = end_event["payload"]
            end = _as_datetime(end_payload["end_ts"])
            duration_s = int(end_payload.get("duration_s", 0))
            status = end_event["type"].removeprefix("session_")
            note = ""
            for event in group:
                if event["type"] == "session_topic_confirmed":
                    topic = event["payload"]["topic"] or topic
                elif event["type"] == "session_note_set":
                    note = event["payload"]["note"]

        sessions.append(
            {
                "session_id": sid,
                "start": start,
                "end": end,
                "duration_s": duration_s,
                "topic": topic,
                "note": note,
                "status": status,
                "source": source,
            }
        )
    sessions.sort(key=lambda s: s["start"])
    return sessions


def stats_data() -> list[dict[str, Any]]:
    """Rows for the Textual stats TUI, derived from the event log."""
    return [
        {
            "dt": session["end"],
            "end": session["end"],
            "start": session["start"],
            "duration": session["duration_s"],
            "type": "work",
            "topic": session["topic"],
            "note": session["note"],
            "status": session["status"],
        }
        for session in derive_sessions(load_events())
    ]


def import_csv() -> int:
    """One-time import of the legacy end-timestamp CSV; returns rows added."""
    p = paths()
    events = load_events()
    if any(e["type"] == "csv_imported" for e in events):
        return 0
    if not p.csv.exists():
        return 0

    imported = 0
    new_events: list[dict[str, Any]] = []
    with open(p.csv, newline="") as handle:
        for index, row in enumerate(csv.reader(handle)):
            if len(row) < 3 or row[2].strip() != "work":
                continue
            try:
                end = dt.datetime.fromisoformat(row[0])
                duration_s = int(row[1])
            except ValueError:
                continue
            if duration_s <= 0:
                continue
            sid = str(uuid.uuid5(NAMESPACE, f"csv-import:{row[0]}:{row[1]}:{index}"))
            new_events.append(
                {
                    "seq": 0,
                    "ts": end.isoformat(),
                    "session_id": sid,
                    "type": "session_imported",
                    "payload": {
                        "end_ts": end.isoformat(),
                        "duration_s": duration_s,
                        "topic": UNLABELED,
                        "note": "",
                        "source": "csv_import",
                    },
                }
            )
            imported += 1

    if not new_events:
        return 0
    digest = hashlib.sha256(p.csv.read_bytes()).hexdigest()
    new_events.append(
        {
            "seq": 0,
            "ts": _now_iso(),
            "session_id": "",
            "type": "csv_imported",
            "payload": {"csv_path": str(p.csv), "sha256": digest},
        }
    )
    with _locked(p.events_lock):
        p.data_dir.mkdir(parents=True, exist_ok=True)
        with open(p.events, "a") as handle:
            for event in new_events:
                handle.write(json.dumps(event, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    return imported


# ── duration helpers ────────────────────────────────────────────────────────


def minutes(seconds: int | float) -> int:
    """Round half up to whole display minutes."""
    value = (Decimal(str(seconds)) / Decimal(60)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
    return int(value)


def fmt_duration(seconds: int | float) -> str:
    hours, mins = divmod(minutes(seconds), 60)
    return f"{hours}h {mins}m" if hours else f"{mins}m"


def split_segments(session: dict[str, Any]) -> list[dict[str, Any]]:
    """Split the exact active duration at midnight, one segment per clock day."""
    start = session["start"]
    remaining = max(0, int(session["duration_s"]))
    if remaining == 0:
        return [
            {
                "date": start.date(),
                "start": start,
                "end": start,
                "seconds": 0,
                "part": 1,
                "parts": 1,
            }
        ]

    segments = []
    cursor = start
    while remaining > 0:
        day = cursor.date()
        next_midnight = dt.datetime.combine(
            day + dt.timedelta(days=1), dt.time.min, tzinfo=cursor.tzinfo
        )
        chunk_end = min(next_midnight, cursor + dt.timedelta(seconds=remaining))
        seconds = int((chunk_end - cursor).total_seconds())
        if seconds <= 0:
            break
        segments.append(
            {"date": day, "start": cursor, "end": chunk_end, "seconds": seconds}
        )
        remaining -= seconds
        cursor = chunk_end
    for index, segment in enumerate(segments, 1):
        segment["part"] = index
        segment["parts"] = len(segments)
    return segments


def _cell(value: Any) -> str:
    return str(value).replace("\r", "").replace("\n", "<br>").replace("|", r"\|")


# ── markdown renderer ───────────────────────────────────────────────────────


def render_month(year: int, month: int) -> Path:
    """Rebuild one monthly Markdown file atomically from the event log."""
    import calendar

    p = paths()
    sessions = derive_sessions(load_events())

    by_day: dict[dt.date, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    for session in sessions:
        for segment in split_segments(session):
            if segment["date"].year == year and segment["date"].month == month:
                by_day.setdefault(segment["date"], []).append((session, segment))

    month_name = calendar.month_name[month]
    lines = [
        "---",
        f'date: "{year:04d}-{month:02d}"',
        "tags: [pomodoro, timings]",
        f'aliases: ["{month_name} {year} Pomodoro Timings"]',
        "---",
        "",
        f"# Pomodoro Timings by Day - {year:04d}-{month:02d}",
        "",
        "> Generated from the pomodoro event log. Manual edits are overwritten.",
        "",
        "## Monthly Summary",
        "",
        "| Metric | Value |",
        "|---|---:|",
    ]

    month_seconds = sum(
        segment["seconds"] for entries in by_day.values() for _, segment in entries
    )
    month_count = sum(
        len({s["session_id"] for s, _ in entries}) for entries in by_day.values()
    )
    active_days = len(by_day)
    all_starts = [seg["start"] for entries in by_day.values() for _, seg in entries]
    all_ends = [seg["end"] for entries in by_day.values() for _, seg in entries]
    first = min(all_starts).strftime("%Y-%m-%d %H:%M") if all_starts else "-"
    last = max(all_ends).strftime("%Y-%m-%d %H:%M") if all_ends else "-"
    lines += [
        f"| Total focus | {fmt_duration(month_seconds)} |",
        f"| Sessions | {month_count} |",
        f"| Active days | {active_days} |",
        f"| First / Last | {first} / {last} |",
        "",
    ]

    running_seconds = 0
    running_sessions = 0
    for day_number in range(1, calendar.monthrange(year, month)[1] + 1):
        day = dt.date(year, month, day_number)
        entries = by_day.get(day, [])
        day_seconds = sum(segment["seconds"] for _, segment in entries)
        day_sids = {session["session_id"] for session, _ in entries}
        running_seconds += day_seconds
        running_sessions += len(day_sids)

        lines += [
            f"## {day.isoformat()} ({day.strftime('%a')})",
            "",
            f"- **Total focus:** {fmt_duration(day_seconds)}",
            f"- **Sessions:** {len(day_sids)}",
        ]
        if entries:
            spread = (
                f"{min(seg['start'] for _, seg in entries).strftime('%H:%M')}"
                f" - {max(seg['end'] for _, seg in entries).strftime('%H:%M')}"
            )
        else:
            spread = "-"
        lines += [
            f"- **Time spread:** {spread}",
            f"- **Month to date:** {fmt_duration(running_seconds)}"
            f" ({running_sessions} sessions)",
            "",
        ]
        if not entries:
            lines += ["_No sessions._", ""]
            continue

        lines += [
            "| # | Start | End | Min | Topic | Note |",
            "|---:|---:|---:|---:|---|---|",
        ]
        for number, (session, segment) in enumerate(entries, 1):
            topic = session["topic"]
            if segment["parts"] > 1:
                topic = f"{topic} (part {segment['part']}/{segment['parts']})"
            lines.append(
                "| {n} | {start} | {end} | {mins} | {topic} | {note} |".format(
                    n=number,
                    start=segment["start"].strftime("%H:%M"),
                    end=segment["end"].strftime("%H:%M"),
                    mins=minutes(segment["seconds"]),
                    topic=_cell(topic),
                    note=_cell(session["note"]),
                )
            )
        lines.append("")

    p.md_dir.mkdir(parents=True, exist_ok=True)
    target = p.md_dir / f"{year:04d}-{month:02d} - Pomodoro Timings by day.md"
    temporary = target.with_name(f".{target.name}.tmp")
    temporary.write_text("\n".join(lines).rstrip() + "\n")
    os.replace(temporary, target)
    return target


def render_all() -> list[Path]:
    """Rebuild every month that has at least one event."""
    months = {
        (session["start"].year, session["start"].month)
        for session in derive_sessions(load_events())
    }
    return [render_month(year, month) for year, month in sorted(months)]


def render_recent() -> None:
    """Rebuild the month touched by the most recent finalized session."""
    sessions = derive_sessions(load_events())
    if not sessions:
        return
    latest = max(sessions, key=lambda s: s["end"])
    render_month(latest["end"].year, latest["end"].month)


# ── rofi prompts ────────────────────────────────────────────────────────────


def recent_topics(limit: int = 8) -> list[str]:
    topics: list[str] = []
    for session in reversed(derive_sessions(load_events())):
        topic = session["topic"].strip()
        if topic and topic != UNLABELED and topic not in topics:
            topics.append(topic)
        if len(topics) >= limit:
            break
    return topics


def rofi_text(prompt: str, choices: Sequence[str] = ()) -> str | None:
    """Ask rofi for one line of text. Return None on Esc/empty input."""
    command = ["rofi", "-dmenu", "-config", RASI, "-p", prompt]
    if not choices:
        command += [
            "-theme-str",
            'listview {enabled: false;} entry {placeholder: "e.g. DSA graphs";}',
        ]
    try:
        result = subprocess.run(
            command,
            input="".join(f"{choice}\n" for choice in choices),
            text=True,
            capture_output=True,
            check=False,
        )
    except OSError:
        return None
    answer = result.stdout.strip()
    return answer or None


def prompt_start() -> str | None:
    return rofi_text(" What are you studying?", recent_topics())


def prompt_end(session_id: str, topic: str) -> None:
    """Confirm/edit the topic, then collect an optional note."""
    confirmed = rofi_text(" Confirm topic (Esc keeps it)", [topic, *recent_topics()])
    if confirmed is None:
        return
    if confirmed != topic:
        append_event("session_topic_confirmed", session_id, {"topic": confirmed})
    else:
        append_event("session_topic_confirmed", session_id, {"topic": topic})
    note = rofi_text(" Session note (optional)") or ""
    append_event("session_note_set", session_id, {"note": note})
    render_recent()


def spawn_end_prompt(session_id: str, topic: str) -> None:
    """Never block the 1s Polybar tick on rofi."""
    if os.environ.get("POMODORO_PROMPT_MODE") == "sync":
        prompt_end(session_id, topic)
        return
    p = paths()
    with _locked(p.prompt_marker):
        marker = p.prompt_marker.read_text().strip() if p.prompt_marker.exists() else ""
        if marker == session_id:
            return
        p.prompt_marker.write_text(session_id)
    try:
        subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).with_name("pomodoro.py")),
                "prompt-end",
                session_id,
                topic,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        pass


# ── external side effects ───────────────────────────────────────────────────


def notify(message: str, urgency: str = "normal") -> None:
    try:
        subprocess.run(
            ["dunstify", "-u", urgency, "Pomodoro", message],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError:
        pass


def play_sound() -> None:
    if Path(SOUND_FILE).exists():
        try:
            subprocess.Popen(
                ["paplay", SOUND_FILE],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            pass


def music_sync(action: str) -> None:
    ctl = os.environ.get(
        "WHITENOISE_CTL", "/home/ani/.config/i3/scripts/whitenoise-ctl.py"
    )
    if not Path(ctl).is_file():
        return
    try:
        subprocess.run(
            ["python3", ctl, action],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError:
        pass


def music_follow_timer(state: dict[str, Any] | None) -> None:
    if not state:
        return
    if state.get("paused_at") is not None or state["phase"] == "chill":
        music_sync("pause")
    elif state["phase"] == "work":
        music_sync("play")


# ── state and timer ─────────────────────────────────────────────────────────


def state_read() -> dict[str, Any] | None:
    path = paths().state_path
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def state_write(state: dict[str, Any]) -> None:
    p = paths()
    with _locked(p.state_lock):
        temporary = p.state_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(state, sort_keys=True))
        os.replace(temporary, p.state_path)


def state_clear() -> None:
    paths().state_path.unlink(missing_ok=True)


def _elapsed(state: dict[str, Any]) -> int:
    if state.get("paused_at") is not None:
        return max(0, int(state["paused_elapsed_s"]))
    return max(0, int(time.time() - state["started_at"]))


def _end_session(state: dict[str, Any], event_type: str, seconds: int) -> None:
    end_iso = (
        dt.datetime.fromtimestamp(state["started_at"] + seconds, dt.timezone.utc)
        .astimezone()
        .isoformat(timespec="seconds")
    )
    append_event(
        event_type,
        state["session_id"],
        {"end_ts": end_iso, "duration_s": seconds},
        ts=end_iso,
    )


def start(
    work_minutes: int, chill_minutes: int, source: str = "cli"
) -> dict[str, Any] | None:
    """Prompt for a topic, then begin a work block. Cancel creates nothing."""
    if work_minutes <= 0 or chill_minutes <= 0:
        raise ValueError("durations must be positive integers")

    active = state_read()
    if active is not None and active["phase"] == "work":
        _end_session(active, "session_superseded", _elapsed(active))
        spawn_end_prompt(active["session_id"], active["topic"])

    topic = prompt_start()
    if not topic:
        return None

    now = time.time()
    start_iso = (
        dt.datetime.fromtimestamp(now, dt.timezone.utc)
        .astimezone()
        .isoformat(timespec="seconds")
    )
    sid = new_session_id(start_iso, topic, source)
    append_event(
        "session_started",
        sid,
        {
            "ts": start_iso,
            "topic": topic,
            "planned_work_s": work_minutes * 60,
            "planned_break_s": chill_minutes * 60,
            "source": source,
        },
        ts=start_iso,
    )
    state = {
        "session_id": sid,
        "topic": topic,
        "phase": "work",
        "started_at": now,
        "paused_at": None,
        "paused_elapsed_s": 0,
        "planned_work_s": work_minutes * 60,
        "planned_break_s": chill_minutes * 60,
    }
    state_write(state)
    music_follow_timer(state)
    return state


def toggle() -> dict[str, Any] | None:
    state = state_read()
    if state is None:
        return start(DEFAULT_WORK, DEFAULT_CHILL, source="polybar_toggle")
    if state.get("paused_at") is not None:
        state["started_at"] = time.time() - state["paused_elapsed_s"]
        state["paused_at"] = None
        append_event("session_resumed", state["session_id"], {"at": _now_iso()})
    else:
        elapsed = _elapsed(state)
        state["paused_elapsed_s"] = elapsed
        state["paused_at"] = time.time()
        append_event(
            "session_paused",
            state["session_id"],
            {"at": _now_iso(), "elapsed_s": elapsed},
        )
    state_write(state)
    music_follow_timer(state)
    return state


def stop() -> None:
    state = state_read()
    if state is None:
        music_sync("stop")
        return
    if state["phase"] == "work":
        _end_session(state, "session_stopped", _elapsed(state))
        spawn_end_prompt(state["session_id"], state["topic"])
    state_clear()
    music_sync("stop")


def tick() -> str:
    """Render the Polybar label; finalize transitions when needed."""
    state = state_read()
    if state is None:
        return " Start"
    if state.get("paused_at") is not None:
        music_sync("pause")
        return " PAUSED"

    elapsed = _elapsed(state)
    if state["phase"] == "work":
        if elapsed >= state["planned_work_s"]:
            _end_session(state, "session_completed", state["planned_work_s"])
            spawn_end_prompt(state["session_id"], state["topic"])
            state["phase"] = "chill"
            state["started_at"] = time.time()
            state["paused_elapsed_s"] = 0
            state_write(state)
            notify("Work is done, now chill.", "critical")
            play_sound()
            remaining = state["planned_break_s"]
        else:
            remaining = state["planned_work_s"] - elapsed
    else:
        if elapsed >= state["planned_break_s"]:
            state_clear()
            music_sync("stop")
            notify("Chill done. Start a new session when ready.", "critical")
            play_sound()
            return " Start"
        remaining = state["planned_break_s"] - elapsed

    music_follow_timer(state)
    label = " WORK" if state["phase"] == "work" else " CHILL"
    remaining = max(0, remaining)
    return f"{label}: {remaining // 60:02d}:{remaining % 60:02d}"
