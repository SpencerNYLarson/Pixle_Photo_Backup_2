FROM ubuntu:22.04

RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      bash ca-certificates curl unzip socat openjdk-17-jre-headless \
      libpulse0 libnss3 libx11-6 libxcb1 libxcomposite1 libxcursor1 libxi6 libxtst6 \
      libgl1 libasound2 libdbus-1-3 libxdamage1 libxfixes3 libxrandr2 libgbm1 \
      libxkbcommon0 libwayland-client0 \
    && rm -rf /var/lib/apt/lists/*

ENV ANDROID_SDK_ROOT=/opt/android-sdk
COPY entrypoint.sh /usr/local/bin/emulator-entrypoint
COPY install_sdk.sh /usr/local/bin/install-sdk
RUN chmod +x /usr/local/bin/emulator-entrypoint /usr/local/bin/install-sdk
