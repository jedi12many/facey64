"""A face for the mini PC's own screen.

The server sends the same messages to the page that it sends to the C64 (protocol.md): speech with
its mouth positions and mood, the active character, and the wake word's listening state. The page
plays the speech itself. SID tunes are not sent (the page cannot play them, so they stay with the C64);
songs from MUSIC_DIR (~/Music) are: the page plays them and the face dances.

    GET  /          the page (screen/index.html)
    GET  /board.jpg a photo of a board for the face to be made from, if ~/.facey64/board.jpg exists
    GET  /music/N   a song from the library (MUSIC_DIR, ~/Music), with ranges so it can be wound
    GET  /stream    the messages, as they happen, until the page goes away
    POST /key       one letter from the page: T start listening, S stop, P next character

By default it listens on this machine only (SCREEN_HOST=0.0.0.0 to let other devices on the LAN open
it too; like port 6464 it has no authentication). SCREEN_PORT changes the port, 6465 by default.
"""
import os
import queue
import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from config import HOME

PAGE = Path(__file__).resolve().parent.parent / "screen" / "index.html"
SHOWN = (b"AF", b"AC", b"AL", b"AT", b"AX")   # what the page understands
KEYS = b"TSPNE"                         # what it may send back (N another song, E the song ended)


class Viewer:
    """One open page: a queue of messages that its request thread writes out."""

    def __init__(self) -> None:
        self.out: queue.Queue = queue.Queue(maxsize=64)
        self.alive = True

    def put(self, data: bytes) -> None:
        try:
            self.out.put_nowait(data)
        except queue.Full:              # a page that cannot keep up is dropped
            self.alive = False


class Screens:
    def __init__(self) -> None:
        self.viewers: list[Viewer] = []
        self.lock = threading.Lock()
        self.who = b""                  # the last AC, for pages that open later
        self.resolve = lambda i: None   # song number -> file; serve.py sets it
        # keys from the page arrive here, where the server's main loop is already looking
        self.keys_r, self.keys_w = socket.socketpair()
        self.keys_r.setblocking(False)

    def count(self) -> int:
        with self.lock:
            return sum(v.alive for v in self.viewers)

    def broadcast(self, data: bytes) -> None:
        kind = data[:2]
        if kind not in SHOWN:
            return
        with self.lock:
            if kind == b"AC":
                self.who = data
            for v in self.viewers:
                v.put(data)
            self.viewers = [v for v in self.viewers if v.alive]

    def keys(self) -> bytes:
        try:
            return self.keys_r.recv(64)
        except OSError:
            return b""

    def add(self) -> Viewer:
        v = Viewer()
        with self.lock:
            if self.who:
                v.put(self.who)
            self.viewers.append(v)
        return v

    def remove(self, v: Viewer) -> None:
        v.alive = False
        with self.lock:
            if v in self.viewers:
                self.viewers.remove(v)

    def serve(self, port: int | None = None, host: str | None = None) -> bool:
        """Start the web server in the background. False if the port is taken."""
        screens = self
        port = port or int(os.environ.get("SCREEN_PORT", "6465"))
        host = host or os.environ.get("SCREEN_HOST", "127.0.0.1")

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def reply(self, code: int, body: bytes = b"", kind: str = "text/plain") -> None:
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                path = self.path.split("?")[0]
                if path in ("/", "/index.html"):
                    try:
                        self.reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
                    except OSError:
                        self.reply(404, b"screen/index.html is missing")
                elif path == "/board.jpg":          # a photo of a real board (bot board)
                    try:
                        self.reply(200, (HOME / "board.jpg").read_bytes(), "image/jpeg")
                    except OSError:
                        self.reply(404)
                elif path.startswith("/music/"):
                    self.song(path[7:])
                elif path == "/stream":
                    self.stream()
                else:
                    self.reply(404)

            def song(self, number: str) -> None:
                file = screens.resolve(int(number)) if number.isdigit() else None
                if not file:
                    return self.reply(404)
                kinds = {".mp3": "audio/mpeg", ".flac": "audio/flac", ".ogg": "audio/ogg", ".opus": "audio/ogg",
                         ".wav": "audio/wav", ".m4a": "audio/mp4", ".aac": "audio/aac"}
                size, start, end, code = file.stat().st_size, 0, file.stat().st_size - 1, 200
                if match := re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or ""):
                    a, b = match.groups()
                    start, end = (int(a), int(b) if b else end) if a else (max(0, size - int(b or 0)), end)
                    end = min(end, size - 1)
                    code = 206
                if start > end or start >= size:
                    return self.reply(416)
                self.send_response(code)
                self.send_header("Content-Type", kinds.get(file.suffix.lower(), "application/octet-stream"))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(end - start + 1))
                if code == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                try:
                    with open(file, "rb") as f:
                        f.seek(start)
                        left = end - start + 1
                        while left > 0 and (chunk := f.read(min(65536, left))):
                            self.wfile.write(chunk)
                            left -= len(chunk)
                except OSError:
                    pass

            def stream(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                v = screens.add()
                try:
                    while v.alive:
                        try:
                            data = v.out.get(timeout=15)
                        except queue.Empty:
                            data = b"\0"            # keeps the connection from looking dead
                        self.wfile.write(data)
                        self.wfile.flush()
                except OSError:
                    pass
                finally:
                    screens.remove(v)

            def do_POST(self) -> None:
                # a page from another site cannot add this header without our say-so
                if self.path != "/key" or self.headers.get("X-Facey") != "1":
                    return self.reply(403)
                size = min(int(self.headers.get("Content-Length") or 0), 8)
                keys = bytes(b for b in self.rfile.read(size) if b in KEYS)
                if keys:
                    screens.keys_w.send(keys)
                self.reply(204)

        try:
            httpd = ThreadingHTTPServer((host, port), Handler)
        except OSError as e:
            print(f"screen: port {port} is not available ({e})")
            return False
        httpd.daemon_threads = True
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        print(f"screen: http://{host if host != '0.0.0.0' else 'this-machine'}:{port}/")
        return True
