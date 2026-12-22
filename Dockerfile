# Outils de la clé radio (facultatifs à l'usage) : pilote rtl-sdr-blog (clés V4 comprises) et redsea (RDS FM)
FROM python:3.13-slim AS sdr
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates build-essential cmake pkg-config \
      libusb-1.0-0-dev meson ninja-build libsndfile1-dev libliquid-dev nlohmann-json3-dev \
    && git clone --depth 1 https://github.com/rtlsdrblog/rtl-sdr-blog /src/rtl \
    && cmake -S /src/rtl -B /build/rtl -DINSTALL_UDEV_RULES=OFF -DDETACH_KERNEL_DRIVER=ON -DCMAKE_INSTALL_PREFIX=/opt/sdr \
    && cmake --build /build/rtl -j"$(nproc)" && cmake --install /build/rtl \
    && git clone --depth 1 https://github.com/windytan/redsea /src/redsea \
    && cd /src/redsea && meson setup build && meson compile -C build && install -m 755 build/redsea /opt/sdr/bin/redsea

FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg tzdata ca-certificates fonts-inter fonts-dejavu-core \
      welle.io libusb-1.0-0 libsndfile1 libliquid-dev \
    && rm -rf /var/lib/apt/lists/*
COPY --from=sdr /opt/sdr /opt/sdr
ENV LD_LIBRARY_PATH=/opt/sdr/lib PATH=/opt/sdr/bin:$PATH QT_QPA_PLATFORM=offscreen
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY onderra ./onderra
ENV DATA_DIR=/data TZ=Europe/Paris PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8790
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8790/healthz')"
CMD ["uvicorn", "onderra.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8790", "--proxy-headers", "--forwarded-allow-ips", "*"]
