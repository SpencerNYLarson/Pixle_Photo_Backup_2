#!/bin/bash
set -euo pipefail

export ANDROID_SDK_ROOT="${ANDROID_SDK_ROOT:-/opt/android-sdk}"
export ANDROID_AVD_HOME="${ANDROID_AVD_HOME:-/tmp/.android/avd}"
export HOME="${HOME:-/tmp}"

# Expose the emulator's adb port on all interfaces so the host can connect.
socat TCP-LISTEN:6555,fork,reuseaddr TCP:127.0.0.1:5555 &

exec "$ANDROID_SDK_ROOT/emulator/emulator" -no-metrics "$@"
