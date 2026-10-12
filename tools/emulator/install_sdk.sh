#!/bin/bash
# Runs inside the pixle-emulator image (see setup_sdk.sh).
set -euo pipefail

export ANDROID_SDK_ROOT="${ANDROID_SDK_ROOT:-/opt/android-sdk}"
export ANDROID_AVD_HOME="${ANDROID_AVD_HOME:-/root/.android/avd}"
AVD_NAME="${AVD_NAME:-pixle}"
CMDLINE="$ANDROID_SDK_ROOT/cmdline-tools/latest/bin"

if [ ! -x "$CMDLINE/sdkmanager" ]; then
  mkdir -p "$ANDROID_SDK_ROOT/cmdline-tools"
  curl -fsSL -o /tmp/cmdline-tools.zip \
    https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip
  unzip -q /tmp/cmdline-tools.zip -d /tmp/cmdline-tools
  mv /tmp/cmdline-tools/cmdline-tools "$ANDROID_SDK_ROOT/cmdline-tools/latest"
fi

if [ ! -d "$ANDROID_SDK_ROOT/system-images/android-30/default/x86_64" ]; then
  # `yes` dies with SIGPIPE once sdkmanager is done; that is not a failure.
  (yes | "$CMDLINE/sdkmanager" --sdk_root="$ANDROID_SDK_ROOT" --licenses > /dev/null) || true
  "$CMDLINE/sdkmanager" --sdk_root="$ANDROID_SDK_ROOT" --install \
    "platform-tools" "emulator" "system-images;android-30;default;x86_64"
fi

if [ ! -d "$ANDROID_AVD_HOME/$AVD_NAME.avd" ]; then
  echo no | "$CMDLINE/avdmanager" create avd --name "$AVD_NAME" \
    --package "system-images;android-30;default;x86_64" --force
fi
echo "sdk + avd ready"
