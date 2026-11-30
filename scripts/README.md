# Polybar Scripts - made by ani

This directory contains various scripts that my Polybar modules utilize to display dynamic information. I've written or adapted these scripts to fetch specific data points that aren't directly available through standard Polybar modules, or to customize their output to my liking.

## Scripts included

- `get_wallpaper.sh`: I use this script to retrieve information about my current wallpaper, which can then be displayed or used by other parts of my system.
- `network_speed.sh`: This script helps me monitor my current network upload and download speeds, providing real-time feedback directly on my bar.
- `polybar-xo-currency.py`: I wrote this Python script to fetch and display currency exchange rates, which is useful for me to keep track of specific financial information.
- `pomodoro.sh`: Thin compatibility shim that Polybar and the rofi menu call every second.
- `pomodoro.py` / `pomodoro_lib.py`: The timer core, deterministic JSONL event log, rofi prompts, and Markdown renderer. The event log lives at `~/.local/share/pomodoro/events.jsonl`; monthly files are written to `~/blog/content/Private/Pomodoro/`.
- `rofi_pomodoro.sh`: Right-click menu for presets, custom durations, stats, and stop.
- `pomodoro_stats.py`: Textual dashboard (Today / Weekly / Monthly), derived from the event log.
- `system_updates.sh`: This script checks for available system updates, alerting me when I need to update my packages.

Useful commands:

```bash
python3 pomodoro.py import                  # one-time legacy CSV import (idempotent)
python3 pomodoro.py render                  # rebuild every monthly Markdown file
python3 pomodoro.py render 2026 11          # rebuild one month
python3 -m pytest -q tests                  # unit tests
bash tests/test_pomodoro.sh                 # isolated integration tests
```

All paths can be overridden with `POMODORO_STATE_DIR`, `POMODORO_DATA_DIR`,
`POMODORO_MD_DIR`, `POMODORO_LOG_FILE`, and `POMODORO_PROMPT_MODE` for isolated
testing. No test touches the live timer or the real white-noise player.

I've made sure these scripts are executable and provide the output in a format that Polybar can easily consume.