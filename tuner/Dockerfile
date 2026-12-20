# Récepteur DAB+ d'Onderra : welle-cli (mode serveur web) sur une clé RTL-SDR.
# Pilote rtl-sdr-blog compilé depuis les sources : nécessaire pour les clés RTL-SDR Blog V4 (tuner R828D).
FROM debian:trixie-slim AS rtlsdr
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates build-essential cmake pkg-config libusb-1.0-0-dev \
    && git clone --depth 1 https://github.com/rtlsdrblog/rtl-sdr-blog /src \
    && cmake -S /src -B /build -DINSTALL_UDEV_RULES=OFF -DDETACH_KERNEL_DRIVER=ON -DCMAKE_INSTALL_PREFIX=/opt/rtlsdr \
    && cmake --build /build -j"$(nproc)" && cmake --install /build

FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends welle.io libusb-1.0-0 ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
COPY --from=rtlsdr /opt/rtlsdr /opt/rtlsdr
# la bibliothèque rtl-sdr-blog passe devant celle de Debian
ENV LD_LIBRARY_PATH=/opt/rtlsdr/lib PATH=/opt/rtlsdr/bin:$PATH QT_QPA_PLATFORM=offscreen
ENV DAB_CHANNEL=5A DAB_PORT=7979
EXPOSE 7979
HEALTHCHECK --interval=60s --timeout=5s CMD curl -fs http://127.0.0.1:${DAB_PORT}/mux.json >/dev/null || exit 1
CMD ["sh", "-c", "exec welle-cli -c \"$DAB_CHANNEL\" -w \"$DAB_PORT\""]
