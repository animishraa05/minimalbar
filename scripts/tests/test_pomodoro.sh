#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────
# Isolated integration tests: pomodoro timer <-> white noise
#
#   bash ~/.config/polybar/scripts/tests/test_pomodoro.sh
#   TEST_SECTIONS=ctl,dunst bash ...   # run a subset
#
# All state/data/socket/audio paths are redirected to a temp dir, so
# a running real pomodoro session and the real mpv are untouched.
# ─────────────────────────────────────────────────────────────
set -uo pipefail

SCRIPTS="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
POMODORO="${POMODORO:-$SCRIPTS/pomodoro.sh}"
ROFI="${ROFI:-$SCRIPTS/rofi_pomodoro.sh}"
WRAPPER="${WHITENOISE_WRAPPER:-/home/ani/.config/i3/scripts/whitenoise.sh}"
CTL="${WHITENOISE_CTL:-/home/ani/.config/i3/scripts/whitenoise-ctl.py}"
REAL_DUNSTIFY="$(command -v dunstify)"

TMP="$(mktemp -d /tmp/opencode/pomodoro-test.XXXXXX)"
export TEST_TMP="$TMP"
PASS=0
FAIL=0

cleanup() {
    python3 "$CTL" stop >/dev/null 2>&1 || true
    rm -rf "$TMP"
}
trap cleanup EXIT

mkdir -p "$TMP/state" "$TMP/data" "$TMP/md" "$TMP/shims"

# PATH shims: capture notifications and drive rofi non-interactively.
cat > "$TMP/shims/dunstify" <<'EOF'
#!/bin/bash
echo "$*" >> "$TEST_TMP/dunst.log"
EOF
cat > "$TMP/shims/rofi" <<'EOF'
#!/bin/bash
n=$(cat "$TEST_TMP/rofi.index" 2>/dev/null || echo 0)
n=$((n + 1))
echo "$n" > "$TEST_TMP/rofi.index"
line=$(sed -n "${n}p" "$TEST_TMP/rofi.choices")
[ -z "$line" ] && exit 1
printf '%s\n' "$line"
EOF
chmod +x "$TMP/shims/dunstify" "$TMP/shims/rofi"

# Test-only paths (the scripts under test must honour these).
export POMODORO_STATE_DIR="$TMP/state"
export POMODORO_DATA_DIR="$TMP/data"
export POMODORO_MD_DIR="$TMP/md"
export POMODORO_LOG_FILE="$TMP/history.csv"
export POMODORO_PROMPT_MODE=sync
export WHITENOISE_CTL="$CTL"
export WHITENOISE_SOCKET="$TMP/mpv.sock"
export WHITENOISE_PID_FILE="$TMP/mpv.pid"
export WHITENOISE_STATE_FILE="$TMP/whitenoise.state"
export WHITENOISE_AUDIO="$TMP/silent.wav"
export PATH="$TMP/shims:$PATH"

# One second of digital silence, looped by mpv -> audible-neutral tests.
python3 - "$WHITENOISE_AUDIO" <<'PY'
import sys, wave
with wave.open(sys.argv[1], "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(8000)
    w.writeframes(b"\x00\x00" * 8000)
PY

ctl() { python3 "$CTL" "$@"; }
STATE_JSON="$POMODORO_STATE_DIR/polybar_pomodoro_state_v2.json"
state_field() {
    python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d.get(sys.argv[2], ""))' \
        "$STATE_JSON" "$1" 2>/dev/null || true
}
backdate() {
    python3 - "$(( $(date +%s) - $1 ))" "$STATE_JSON" <<'PY'
import json, sys
path = sys.argv[2]
with open(path) as handle:
    state = json.load(handle)
state["started_at"] = float(sys.argv[1])
with open(path, "w") as handle:
    json.dump(state, handle)
PY
}
state_json_gone() { [[ ! -e "$STATE_JSON" ]]; }

ok() { printf '  PASS  %s\n' "$1"; PASS=$((PASS + 1)); }
bad() { printf '  FAIL  %s\n' "$1"; FAIL=$((FAIL + 1)); }
eq() {
    if [[ "$2" == "$3" ]]; then ok "$1"; else bad "$1 — expected [$2], got [$3]"; fi
}
has() {
    if [[ "$3" == *"$2"* ]]; then ok "$1"; else bad "$1 — [$2] not in [$3]"; fi
}
gt() {
    if (( $2 > $3 )); then ok "$1"; else bad "$1 — expected $2 > $3"; fi
}
le() {
    if (( $2 <= $3 )); then ok "$1"; else bad "$1 — expected $2 <= $3"; fi
}

reset_state() {
    ctl stop >/dev/null 2>&1 || true
    rm -f "$POMODORO_STATE_DIR"/* "$TEST_TMP/dunst.log"
    : > "$TEST_TMP/dunst.log"
}
reset_rofi() {
    : > "$TEST_TMP/rofi.index"
    : > "$TEST_TMP/rofi.choices"
}
answers() {
    printf '%s\n' "$@" > "$TEST_TMP/rofi.choices"
    : > "$TEST_TMP/rofi.index"
}
guard_isolated() {
    if ! grep -q 'POMODORO_STATE_DIR' "$SCRIPTS/pomodoro_lib.py"; then
        bad "REFUSED: core lacks isolated state support (live timer at risk)"
        return 1
    fi
    return 0
}

# ── mpv controller ────────────────────────────────────────────
test_ctl() {
    printf '\n[ctl]\n'
    ctl stop >/dev/null 2>&1 || true
    eq "initial status is stopped" "stopped" "$(ctl status 2>&1)"

    ctl play >/dev/null 2>&1
    sleep 0.6
    eq "play starts the player" "playing" "$(ctl status 2>&1)"
    local pid1
    pid1="$(cat "$WHITENOISE_PID_FILE" 2>/dev/null)"
    [[ -n "$pid1" ]] && ok "pid file written" || bad "pid file missing"

    ctl play >/dev/null 2>&1
    eq "play is idempotent (no respawn)" "$pid1" "$(cat "$WHITENOISE_PID_FILE" 2>/dev/null)"

    ctl pause >/dev/null 2>&1
    eq "pause pauses the player" "paused" "$(ctl status 2>&1)"
    eq "state file tracks pause" "paused" "$(cat "$WHITENOISE_STATE_FILE" 2>/dev/null)"

    ctl play >/dev/null 2>&1
    eq "play resumes the player" "playing" "$(ctl status 2>&1)"

    ctl stop >/dev/null 2>&1
    eq "stop stops the player" "stopped" "$(ctl status 2>&1)"
    [[ ! -f "$WHITENOISE_PID_FILE" ]] && ok "stop removes pid file" || bad "pid file left behind"
    [[ ! -S "$WHITENOISE_SOCKET" ]] && ok "stop removes socket" || bad "socket left behind"
}

# ── timer state machine ───────────────────────────────────────
test_timer() {
    guard_isolated || return
    printf '\n[timer]\n'
    local out pair

    # Default start (polybar click when stopped) = 40/20 + topic prompt + music.
    reset_state; answers "DSA graphs"
    "$POMODORO" toggle
    eq "default start: work phase" "work" "$(state_field phase)"
    eq "default start: 40m work" "2400" "$(state_field planned_work_s)"
    eq "default start: 20m break" "1200" "$(state_field planned_break_s)"
    sleep 0.6
    eq "default start: music playing" "playing" "$(ctl status 2>&1)"
    out="$("$POMODORO")"
    [[ "$out" == " WORK: "* ]] && ok "format: WORK label" || bad "format: WORK label [$out]"

    # Presets and custom durations all start music.
    for pair in "40 10" "50 15" "45 15"; do
        reset_state; answers "DSA graphs"
        "$POMODORO" start $pair
        sleep 0.6
        eq "start $pair: music playing" "playing" "$(ctl status 2>&1)"
    done

    # Click pause / resume.
    reset_state; answers "DSA graphs"
    "$POMODORO" start 40 10
    sleep 0.6
    "$POMODORO" toggle
    [[ -n "$(state_field paused_at)" ]] && ok "click pause writes pause timestamp" || bad "pause timestamp missing"
    eq "click pause: music paused" "paused" "$(ctl status 2>&1)"
    eq "paused label unchanged" " PAUSED" "$("$POMODORO")"
    "$POMODORO" toggle
    eq "click resume: music playing" "playing" "$(ctl status 2>&1)"

    # Work -> chill. End prompt confirms topic and takes an optional note.
    reset_state; answers "DSA graphs" "DSA graphs" ""
    "$POMODORO" start 1 1
    sleep 0.6
    backdate 61
    out="$("$POMODORO")"
    eq "work done: phase is chill" "chill" "$(state_field phase)"
    [[ "$out" == " CHILL: "* ]] && ok "work done: CHILL label" || bad "work done: label [$out]"
    eq "work done: music paused" "paused" "$(ctl status 2>&1)"
    has "work done: notification text" "Work is done, now chill." "$(cat "$TEST_TMP/dunst.log")"
    has "work done: critical urgency" "-u critical" "$(cat "$TEST_TMP/dunst.log")"

    # Chill -> idle: the next work block requires an explicit start + topic.
    backdate 61
    "$POMODORO" >/dev/null
    eq "chill done: label is Start" " Start" "$("$POMODORO")"
    state_json_gone && ok "chill done: state cleared" || bad "chill done: state left behind"
    eq "chill done: music stopped" "stopped" "$(ctl status 2>&1)"
    has "chill done: notification text" "Chill done." "$(cat "$TEST_TMP/dunst.log")"
    eq "two critical transition notifications" "2" "$(grep -c -- '-u critical' "$TEST_TMP/dunst.log")"

    # Resuming a paused timer during chill must NOT restart music.
    reset_state; answers "DSA graphs" "DSA graphs" ""
    "$POMODORO" start 1 1
    sleep 0.6
    backdate 61
    "$POMODORO" >/dev/null
    "$POMODORO" toggle
    "$POMODORO" toggle
    eq "resume during chill keeps music paused" "paused" "$(ctl status 2>&1)"

    # Strict per-tick enforcement (manual override reverted within 1s).
    reset_state; answers "DSA graphs" "DSA graphs" ""
    "$POMODORO" start 1 1
    sleep 0.6
    ctl pause >/dev/null 2>&1
    eq "manual mute during work" "paused" "$(ctl status 2>&1)"
    "$POMODORO" >/dev/null
    eq "tick re-forces play during work" "playing" "$(ctl status 2>&1)"
    backdate 61
    "$POMODORO" >/dev/null
    ctl play >/dev/null 2>&1
    eq "manual play during chill" "playing" "$(ctl status 2>&1)"
    "$POMODORO" >/dev/null
    eq "tick re-forces pause during chill" "paused" "$(ctl status 2>&1)"

    # Stop clears state and quits the player.
    answers "DSA graphs" "DSA graphs" ""
    "$POMODORO" stop
    eq "stop label" " Start" "$("$POMODORO")"
    eq "stop quits music" "stopped" "$(ctl status 2>&1)"
    state_json_gone && ok "stop removes state" || bad "stop left state behind"

    # No timer: standalone white noise is left alone.
    reset_state
    ctl play >/dev/null 2>&1
    sleep 0.6
    "$POMODORO" >/dev/null
    eq "no timer: tick leaves music alone" "playing" "$(ctl status 2>&1)"

    # Partial-session logging still writes to the isolated log files.
    reset_state; answers "DSA graphs" "DSA graphs" ""
    "$POMODORO" start 1 1
    sleep 0.6
    "$POMODORO" stop
    [[ -s "$POMODORO_DATA_DIR/events.jsonl" ]] && ok "event log written" || bad "event log empty"
    grep -q '"type": "session_stopped"' "$POMODORO_DATA_DIR/events.jsonl" \
        && ok "partial session recorded as stopped" || bad "no stopped session in event log"
}

# ── rofi menu paths ───────────────────────────────────────────
test_rofi() {
    guard_isolated || return
    printf '\n[rofi]\n'

    reset_state; reset_rofi
    printf '40 / 10\nDSA graphs\n' > "$TEST_TMP/rofi.choices"
    "$ROFI" >/dev/null 2>&1
    eq "preset: work phase" "work" "$(state_field phase)"
    eq "preset: durations 40/10" "2400" "$(state_field planned_work_s)"
    sleep 0.6
    eq "preset: music playing" "playing" "$(ctl status 2>&1)"
    has "preset: started notification" "Started: 40m work / 10m break" "$(cat "$TEST_TMP/dunst.log")"

    reset_state; reset_rofi
    printf 'Custom\n45\n15\nML lecture\n' > "$TEST_TMP/rofi.choices"
    "$ROFI" >/dev/null 2>&1
    eq "custom: work duration 45" "2700" "$(state_field planned_work_s)"
    eq "custom: break duration 15" "900" "$(state_field planned_break_s)"
    sleep 0.6
    eq "custom: music playing" "playing" "$(ctl status 2>&1)"

    reset_state; reset_rofi
    printf 'Stop\n' > "$TEST_TMP/rofi.choices"
    "$ROFI" >/dev/null 2>&1
    eq "rofi Stop: music stopped" "stopped" "$(ctl status 2>&1)"
}

# ── real dunst (not the shim) ─────────────────────────────────
test_dunst() {
    printf '\n[dunst]\n'
    local base after3 after12
    base="$(dunstctl count displayed)"
    "$REAL_DUNSTIFY" -u critical "Pomodoro test" "critical timeout check" >/dev/null
    sleep 3
    after3="$(dunstctl count displayed)"
    sleep 9
    after12="$(dunstctl count displayed)"
    gt "critical notification visible at 3s" "$after3" "$base"
    le "critical notification gone by 12s" "$after12" "$base"
}

# ── i3 keybind wrapper ───────────────────────────────────────
test_wrapper() {
    printf '\n[keybind wrapper]\n'
    ctl stop >/dev/null 2>&1 || true
    bash "$WRAPPER" >/dev/null 2>&1
    sleep 0.6
    eq "mod+shift+m starts white noise" "playing" "$(ctl status 2>&1)"
    bash "$WRAPPER" >/dev/null 2>&1
    eq "mod+shift+m pauses white noise" "paused" "$(ctl status 2>&1)"
}

# ── syntax ────────────────────────────────────────────────────
test_syntax() {
    printf '\n[syntax]\n'
    bash -n "$POMODORO" && ok "pomodoro.sh syntax" || bad "pomodoro.sh syntax"
    bash -n "$ROFI" && ok "rofi_pomodoro.sh syntax" || bad "rofi_pomodoro.sh syntax"
    bash -n "$WRAPPER" && ok "whitenoise.sh syntax" || bad "whitenoise.sh syntax"
    for file in pomodoro.py pomodoro_lib.py pomodoro_stats.py; do
        python3 -c 'import ast,sys; ast.parse(open(sys.argv[1]).read())' "$SCRIPTS/$file" \
            && ok "$file syntax" || bad "$file syntax"
    done
    python3 -c 'import ast,sys; ast.parse(open(sys.argv[1]).read())' "$CTL" \
        && ok "whitenoise-ctl.py syntax" || bad "whitenoise-ctl.py syntax"
}

printf 'Pomodoro integration tests (isolated)\n'
IFS=',' read -ra SECTIONS <<< "${TEST_SECTIONS:-ctl,timer,rofi,dunst,wrapper,syntax}"
for section in "${SECTIONS[@]}"; do
    case "$section" in
        ctl)     test_ctl ;;
        timer)   test_timer ;;
        rofi)    test_rofi ;;
        dunst)   test_dunst ;;
        wrapper) test_wrapper ;;
        syntax)  test_syntax ;;
        *)       bad "unknown section: $section" ;;
    esac
done

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
(( FAIL == 0 ))
