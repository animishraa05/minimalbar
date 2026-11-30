"""Shared pytest fixtures for pomodoro tests.

Every filesystem and external-command path is redirected into a tmp dir so the
live timer, white-noise player, and real rofi session are never touched.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
print("CONFTEST", SCRIPTS, file=sys.stderr)
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
print("SYSPATH0", sys.path[:3], file=sys.stderr)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    state_dir = tmp_path / "state"
    data_dir = tmp_path / "data"
    md_dir = tmp_path / "md"
    bin_dir = tmp_path / "bin"
    for directory in (state_dir, data_dir, md_dir, bin_dir):
        directory.mkdir(parents=True)

    choices = tmp_path / "rofi.choices"
    index = tmp_path / "rofi.index"
    choices.touch()
    index.touch()
    dunst_log = tmp_path / "dunst.log"
    dunst_log.touch()

    rofi = bin_dir / "rofi"
    rofi.write_text(
        "#!/bin/bash\n"
        'n=$(cat "$TEST_ROFI_INDEX" 2>/dev/null || echo 0)\n'
        "n=$((n + 1))\n"
        'echo "$n" > "$TEST_ROFI_INDEX"\n'
        'line=$(sed -n "${n}p" "$TEST_ROFI_CHOICES")\n'
        '[ -z "$line" ] && exit 1\n'
        'printf "%s\\n" "$line"\n'
    )
    rofi.chmod(0o755)

    dunstify = bin_dir / "dunstify"
    dunstify.write_text('#!/bin/bash\necho "$*" >> "$TEST_DUNST_LOG"\n')
    dunstify.chmod(0o755)

    monkeypatch.setenv("POMODORO_STATE_DIR", str(state_dir))
    monkeypatch.setenv("POMODORO_DATA_DIR", str(data_dir))
    monkeypatch.setenv("POMODORO_MD_DIR", str(md_dir))
    monkeypatch.setenv("POMODORO_LOG_FILE", str(tmp_path / "legacy.csv"))
    monkeypatch.setenv("POMODORO_PROMPT_MODE", "sync")
    monkeypatch.setenv("TEST_ROFI_CHOICES", str(choices))
    monkeypatch.setenv("TEST_ROFI_INDEX", str(index))
    monkeypatch.setenv("TEST_DUNST_LOG", str(dunst_log))
    monkeypatch.setenv("WHITENOISE_CTL", str(tmp_path / "no-whitenoise-ctl.py"))
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")

    return SimpleNamespace(
        tmp=tmp_path,
        state_dir=state_dir,
        data_dir=data_dir,
        md_dir=md_dir,
        bin_dir=bin_dir,
        choices=choices,
        index=index,
        dunst_log=dunst_log,
        events=data_dir / "events.jsonl",
    )


def set_choices(env: SimpleNamespace, *lines: str) -> None:
    """Replace the scripted rofi answers and reset the cursor."""
    env.choices.write_text("".join(f"{line}\n" for line in lines))
    env.index.write_text("")
