# Opensky: Electron desktop agent, run against the host display (see README).
# The Linux tar.gz release is downloaded and verified at build time; bump
# OPENSKY_VERSION to update. No AppImage/FUSE is needed inside a container.
ARG DEBIAN_TAG=trixie-slim
ARG OPENSKY_VERSION=0.9.0

FROM debian:${DEBIAN_TAG}
ARG OPENSKY_VERSION
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl \
      fonts-liberation \
      libatk-bridge2.0-0t64 libatk1.0-0t64 libasound2t64 libcairo2 libcups2t64 \
      libdrm2 libgbm1 libglib2.0-bin libgtk-3-0t64 libnspr4 libnss3 libpango-1.0-0 libpulse0 \
      libsecret-1-0 libxcomposite1 libxdamage1 libxfixes3 libxkbcommon0 \
      libxrandr2 libxss1 \
      xdotool wtype grim wl-clipboard xdg-utils systemd \
      python3 python3-gi gir1.2-gst-plugins-base-1.0 gstreamer1.0-pipewire \
    && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL -o "/tmp/Opensky-${OPENSKY_VERSION}-linux-x64.tar.gz" \
      "https://github.com/saadkamal/opensky/releases/download/v${OPENSKY_VERSION}/Opensky-${OPENSKY_VERSION}-linux-x64.tar.gz" \
    && curl -fsSL -o /tmp/SHA256SUMS \
      "https://github.com/saadkamal/opensky/releases/download/v${OPENSKY_VERSION}/SHA256SUMS" \
    && grep " Opensky-${OPENSKY_VERSION}-linux-x64.tar.gz" /tmp/SHA256SUMS | (cd /tmp && sha256sum -c -) \
    && mkdir -p /opt/opensky \
    && tar -xzf "/tmp/Opensky-${OPENSKY_VERSION}-linux-x64.tar.gz" -C /opt/opensky \
    && rm -f "/tmp/Opensky-${OPENSKY_VERSION}-linux-x64.tar.gz" /tmp/SHA256SUMS \
    && ln -s "/opt/opensky/Opensky-${OPENSKY_VERSION}-linux-x64/opensky" /usr/local/bin/opensky \
    && chown root:root "/opt/opensky/Opensky-${OPENSKY_VERSION}-linux-x64/chrome-sandbox" \
    && chmod 4755 "/opt/opensky/Opensky-${OPENSKY_VERSION}-linux-x64/chrome-sandbox"

# xdg-open calls this via $BROWSER (compose) to open links in the host browser.
COPY portal-open.sh /usr/local/bin/opensky-open
RUN chmod 755 /usr/local/bin/opensky-open

# Writable HOME for the Electron profile (named volume, see docker-compose.yml).
RUN mkdir -p /home/opensky && chmod 777 /home/opensky
ENV HOME=/home/opensky
ENTRYPOINT ["opensky"]
