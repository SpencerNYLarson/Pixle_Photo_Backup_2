#!/usr/bin/env bash
# One-time host-side setup: build the emulator image and install the Android
# SDK + system image + AVD under $ANDROID_SDK_ROOT (default /ssd/spencer/android-sdk).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SDK_ROOT="${ANDROID_SDK_ROOT:-/ssd/spencer/android-sdk}"
AVD_HOME="$SDK_ROOT/avd"
AVD_NAME="${PIXLE_EMULATOR_AVD:-pixle}"
IMAGE="${PIXLE_EMULATOR_IMAGE:-pixle-emulator}"

mkdir -p "$SDK_ROOT" "$AVD_HOME"
docker build -t "$IMAGE" "$HERE"

docker run --rm \
  --user "$(id -u):$(id -g)" \
  -e HOME=/tmp \
  -v "$SDK_ROOT:/opt/android-sdk" \
  -v "$AVD_HOME:/tmp/.android/avd" \
  -e ANDROID_AVD_HOME=/tmp/.android/avd \
  -e AVD_NAME="$AVD_NAME" \
  "$IMAGE" /usr/local/bin/install-sdk
