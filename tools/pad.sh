#!/bin/sh
# Gamepad presses on the connected device ($@: KEYCODE names without the prefix, e.g. BUTTON_A DPAD_DOWN),
# held PAD_HOLD ms each (150), PAD_GAP s apart (1.5); then, after PAD_WAIT s (2), a screenshot to build/pad.png of the
# game repository (PORT_GAME_ROOT, else the one that holds this repository as ext/android-port-build).
# Instant presses get lost in games that sample the pad once a frame. The `input` of older Android versions (13, for
# one) cannot hold a key and would send "--duration 150" as a key of its own (150 is number pad 6), so there the
# presses are instant, and a line on stderr says so.
export MSYS_NO_PATHCONV=1
A="${ADB:-adb}"
GAME="${PORT_GAME_ROOT:-$(dirname "$0")/../../..}"
HOLD="--duration ${PAD_HOLD:-150} "
"$A" shell "input 2>&1" </dev/null | grep -e --duration >/dev/null || {
    HOLD=
    echo "pad.sh: this device's input cannot hold a key; the presses are instant" >&2
}
for k in "$@"; do "$A" shell "input gamepad keyevent ${HOLD}KEYCODE_$k"; sleep "${PAD_GAP:-1.5}"; done
sleep "${PAD_WAIT:-2}"
mkdir -p "$GAME/build"
"$A" exec-out screencap -p > "$GAME/build/pad.png"
