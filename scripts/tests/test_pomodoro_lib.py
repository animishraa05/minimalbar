"""TDD suite for the deterministic pomodoro log, renderer, and timer core."""

from __future__ import annotations

import datetime as dt
import subprocess
from pathlib import Path

import pomodoro_lib as lib

from conftest import set_choices

TZ = dt.timezone(dt.timedelta(hours=5, minutes=30))


def _stamp(day: int, hour: int, minute: int, month: int = 11) -> str:
    return dt.datetime(2026, month, day, hour, minute, tzinfo=TZ).isoformat()


def _seed_session(
    sid: str,
    start: str,
    end: str,
    duration_s: int,
    topic: str = "DSA graphs",
    note: str = "",
    event_type: str = "session_completed",
) -> None:
    lib.append_event(
        "session_started",
        sid,
        {
            "ts": start,
            "topic": topic,
            "planned_work_s": duration_s,
            "planned_break_s": 600,
            "source": "cli",
        },
        ts=start,
    )
    lib.append_event(
        event_type,
        sid,
        {"end_ts": end, "duration_s": duration_s},
        ts=end,
    )
    if note:
        lib.append_event("session_note_set", sid, {"note": note}, ts=end)


# ── event log ───────────────────────────────────────────────────────────────


def test_append_and_derive_sessions(env):
    sid = lib.new_session_id(_stamp(30, 20, 15), "DSA graphs", "cli")
    _seed_session(sid, _stamp(30, 20, 15), _stamp(30, 20, 55), 2400, note="BFS done")

    events = lib.load_events()
    assert len(events) == 3
    assert [e["seq"] for e in events] == [1, 2, 3]
    assert all(e["session_id"] == sid for e in events)

    sessions = lib.derive_sessions(events)
    assert len(sessions) == 1
    session = sessions[0]
    assert session["topic"] == "DSA graphs"
    assert session["note"] == "BFS done"
    assert session["duration_s"] == 2400
    assert session["status"] == "completed"
    assert session["start"].isoformat() == _stamp(30, 20, 15)
    assert session["end"].isoformat() == _stamp(30, 20, 55)


def test_session_id_is_deterministic(env):
    a = lib.new_session_id(_stamp(30, 20, 15), "DSA graphs", "cli")
    b = lib.new_session_id(_stamp(30, 20, 15), "DSA graphs", "cli")
    c = lib.new_session_id(_stamp(30, 20, 15), "ML lecture", "cli")
    assert a == b
    assert a != c


def test_csv_import_is_idempotent(env):
    csv_path = Path(env.tmp / "legacy.csv")
    csv_path.write_text(
        f"{_stamp(30, 20, 15)},2400,work\n{_stamp(29, 10, 0)},1800,work\n"
    )

    assert lib.import_csv() == 2
    first = lib.load_events()
    assert lib.import_csv() == 0
    assert lib.load_events() == first

    sessions = lib.derive_sessions(first)
    assert len(sessions) == 2
    assert {s["topic"] for s in sessions} == {"unlabeled"}
    assert {s["status"] for s in sessions} == {"imported"}


def test_stats_data_shape(env):
    (env.tmp / "legacy.csv").write_text(f"{_stamp(30, 20, 15)},2400,work\n")
    lib.import_csv()
    data = lib.stats_data()
    assert len(data) == 1
    assert data[0]["type"] == "work"
    assert data[0]["topic"] == "unlabeled"
    assert data[0]["duration"] == 2400
    assert data[0]["dt"] == data[0]["end"]


# ── time / duration math ────────────────────────────────────────────────────


def test_minutes_round_to_nearest(env):
    assert lib.minutes(29) == 0
    assert lib.minutes(30) == 1
    assert lib.minutes(90) == 2
    assert lib.minutes(1500) == 25


def test_midnight_split_by_clock_day(env):
    sid = lib.new_session_id(_stamp(30, 23, 50), "ML lecture", "cli")
    _seed_session(sid, _stamp(30, 23, 50), _stamp(1, 0, 10, month=12), 1200)

    session = lib.derive_sessions(lib.load_events())[0]
    segments = lib.split_segments(session)
    assert [(s["date"].isoformat(), s["seconds"]) for s in segments] == [
        ("2026-11-30", 600),
        ("2026-12-01", 600),
    ]


# ── renderer ────────────────────────────────────────────────────────────────


def test_render_month_is_deterministic_and_complete(env):
    (env.tmp / "legacy.csv").write_text(
        f"{_stamp(30, 20, 15)},2400,work\n{_stamp(17, 9, 0)},1500,work\n"
    )
    lib.import_csv()

    first = lib.render_month(2026, 11)
    content1 = first.read_text()
    second = lib.render_month(2026, 11)
    assert first == second
    assert content1 == second.read_text()

    for day in range(1, 31):
        assert f"## 2026-11-{day:02d}" in content1
    assert "unlabeled" in content1
    assert "**Total focus:**" in content1
    assert "**Month to date:**" in content1
    assert "# Pomodoro Timings by Day - 2026-11" in content1
    assert "tags: [pomodoro, timings]" in content1


def test_render_rounds_totals_from_exact_seconds(env):
    sid = lib.new_session_id(_stamp(30, 20, 15), "DSA graphs", "cli")
    _seed_session(sid, _stamp(30, 20, 15), _stamp(30, 20, 16), 90)
    content = lib.render_month(2026, 11).read_text()
    assert "**Total focus:** 2m" in content


def test_render_escapes_markdown_cells(env):
    sid = lib.new_session_id(_stamp(30, 20, 15), "DSA | graphs", "cli")
    _seed_session(
        sid,
        _stamp(30, 20, 15),
        _stamp(30, 20, 16),
        90,
        topic="DSA | graphs",
        note="line1\nline2",
    )
    content = lib.render_month(2026, 11).read_text()
    assert "DSA \\| graphs" in content
    assert "line1<br>line2" in content


# ── timer / prompt flow ─────────────────────────────────────────────────────


def test_cancelled_start_creates_nothing(env):
    set_choices(env, "")
    assert lib.start(40, 10) is None
    assert not (env.state_dir / "state.json").exists()
    assert lib.load_events() == []


def test_start_then_complete_prompts_and_logs(env, monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(lib.time, "time", lambda: clock["now"])
    set_choices(env, "DSA graphs", "DSA graphs", "Finished BFS")

    state = lib.start(40, 10)
    assert state["phase"] == "work"
    assert state["topic"] == "DSA graphs"

    clock["now"] += 2401
    output = lib.tick()
    assert "CHILL" in output

    sessions = lib.derive_sessions(lib.load_events())
    assert len(sessions) == 1
    assert sessions[0]["topic"] == "DSA graphs"
    assert sessions[0]["note"] == "Finished BFS"
    assert sessions[0]["duration_s"] == 2400


def test_paused_time_is_not_studied_time(env, monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(lib.time, "time", lambda: clock["now"])
    set_choices(env, "ML lecture", "ML lecture", "")

    lib.start(40, 10)
    clock["now"] += 10
    lib.toggle()  # pause
    clock["now"] += 990
    lib.tick()  # still paused
    lib.toggle()  # resume
    clock["now"] += 20
    lib.stop()  # only 30s of active work

    session = lib.derive_sessions(lib.load_events())[0]
    assert session["duration_s"] == 30


def test_manual_stop_logs_partial_and_prompts(env, monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(lib.time, "time", lambda: clock["now"])
    set_choices(env, "DSA graphs", "DSA graphs", "Halfway through graphs")

    lib.start(40, 10)
    clock["now"] += 100
    assert lib.stop() is None

    session = lib.derive_sessions(lib.load_events())[0]
    assert session["status"] == "stopped"
    assert session["duration_s"] == 100
    assert session["note"] == "Halfway through graphs"
    assert not (env.state_dir / "state.json").exists()


def test_chill_does_not_auto_start_work(env, monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(lib.time, "time", lambda: clock["now"])
    set_choices(env, "DSA graphs", "DSA graphs", "")

    lib.start(1, 1)
    clock["now"] += 61
    lib.tick()  # work -> chill
    clock["now"] += 61
    output = lib.tick()  # chill -> idle

    assert output == " Start"
    assert lib.state_read() is None
    assert len(lib.load_events()) == 4  # start, complete, topic, note


def test_dismissed_end_prompt_keeps_topic(env, monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(lib.time, "time", lambda: clock["now"])
    set_choices(env, "DSA graphs", "")

    lib.start(1, 1)
    clock["now"] += 61
    lib.tick()

    session = lib.derive_sessions(lib.load_events())[0]
    assert session["topic"] == "DSA graphs"
    assert session["note"] == ""


def test_dunst_notifications_on_transition(env, monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(lib.time, "time", lambda: clock["now"])
    set_choices(env, "DSA graphs", "DSA graphs", "")

    lib.start(1, 1)
    clock["now"] += 61
    lib.tick()
    log = env.dunst_log.read_text()
    assert "Work is done, now chill" in log
    assert "-u critical" in log


# ── CLI shim ────────────────────────────────────────────────────────────────


def test_shell_shim_display_and_start(env):
    shim = Path(__file__).resolve().parents[1] / "pomodoro.sh"
    assert subprocess.check_output(["bash", str(shim)], text=True) == " Start\n"

    set_choices(env, "CLI topic")
    result = subprocess.check_output(["bash", str(shim), "start", "1", "1"], text=True)
    assert result == ""
    assert lib.state_read()["topic"] == "CLI topic"
