#!/usr/bin/env bash

PLAYERS="spotify,ncspot,%any"

GREEN="#7fa563"
FG="#cdcdcd"
FG_ALT="#606079"
PINK="#bb9dbd"

print_status() {
    status=$(playerctl --player="$PLAYERS" status 2>/dev/null)

    if [ "$status" = "Playing" ] || [ "$status" = "Paused" ]; then
        artist=$(playerctl --player="$PLAYERS" metadata artist 2>/dev/null)
        title=$(playerctl --player="$PLAYERS" metadata title 2>/dev/null)
        player_name=$(playerctl --player="$PLAYERS" metadata --format '{{playerName}}' 2>/dev/null)

        if [ -z "$artist" ]; then
            track="$title"
        else
            track="$artist - $title"
        fi

        if [ "${#track}" -gt 20 ]; then
            track="${track:0:18}.."
        fi

        # Match underline color to active player (Green for Spotify/ncspot, Pink for browser)
        if [[ "$player_name" == *"spotify"* ]] || [[ "$player_name" == *"ncspot"* ]]; then
            accent="$GREEN"
            icon="%{T2}%{F$GREEN}󰓇%{F-}%{T-}"
        else
            accent="$PINK"
            icon="%{T2}%{F$PINK}󰎆%{F-}%{T-}"
        fi

        prev_btn="%{A1:playerctl --player=$PLAYERS previous:}%{T2}󰒮%{T-}%{A}"
        next_btn="%{A1:playerctl --player=$PLAYERS next:}%{T2}󰒭%{T-}%{A}"

        if [ "$status" = "Playing" ]; then
            play_btn="%{A1:playerctl --player=$PLAYERS play-pause:}%{T2}%{F$accent}󰏤%{F-}%{T-}%{A}"
            text="%{F$FG}$track%{F-}"
        else
            play_btn="%{A1:playerctl --player=$PLAYERS play-pause:}%{T2}%{F$FG_ALT}󰐊%{F-}%{T-}%{A}"
            text="%{F$FG_ALT}$track%{F-}"
        fi

        echo "%{u$accent}%{+u}$icon  $text  %{F$FG_ALT}$prev_btn $play_btn $next_btn%{F-}%{-u}"
    else
        echo ""
    fi
}

print_status

playerctl --player="$PLAYERS" --follow metadata --format '{{status}} {{title}}' 2>/dev/null | while read -r _; do
    print_status
done
