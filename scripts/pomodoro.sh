#!/bin/bash

# Compatibility shim: Polybar and the rofi menu keep calling this path while
# the timer, event log, and renderer live in Python.
exec python3 "$(dirname "$(readlink -f "$0")")/pomodoro.py" "$@"
