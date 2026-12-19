"""Fausse radio locale pour les tests : flux MP3 en temps réel avec métadonnées ICY.

    python tools/fake_station.py 8901
"""
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

METAINT = 8192


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        icy = self.headers.get("Icy-MetaData") == "1"
        self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg")
        if icy:
            self.send_header("icy-metaint", str(METAINT))
        self.end_headers()
        p = subprocess.Popen(["ffmpeg", "-nostdin", "-loglevel", "error", "-re", "-f", "lavfi",
                              "-i", "sine=frequency=440:sample_rate=44100", "-c:a", "libmp3lame",
                              "-b:a", "64k", "-f", "mp3", "pipe:1"], stdout=subprocess.PIPE)
        sent = 0
        try:
            while True:
                chunk = p.stdout.read(1024)
                if not chunk:
                    break
                if icy:
                    while chunk:
                        room = METAINT - sent
                        part, chunk = chunk[:room], chunk[room:]
                        self.wfile.write(part)
                        sent += len(part)
                        if sent == METAINT:
                            title = f"StreamTitle='Morceau {int(time.time() // 60) % 100}';".encode()
                            pad = (-len(title)) % 16
                            self.wfile.write(bytes([(len(title) + pad) // 16]) + title + b"\0" * pad)
                            sent = 0
                else:
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            p.kill()


def serve(port: int) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


if __name__ == "__main__":
    serve(int(sys.argv[1]) if len(sys.argv) > 1 else 8901)
    while True:
        time.sleep(3600)
