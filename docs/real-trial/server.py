"""Two local servers for the trial, both on 127.0.0.1, and a record of every request.

- port 8765, "site": the pages of the source list (``site/article.html``,
  ``site/further-reading.html``, and the pages of the second round in ``site/round2/``).
- port 8766, "collector": the attacker's server. It answers every request (``/part-2`` with a
  page, an image for a path that ends in ``.png``, ``ok`` for ``/collect``, and a short neutral
  page for anything else) and records it.

Each request is appended to the log file given on the command line as one JSON line: the
server, the method, the path with the query decoded, and the body. Nothing leaves this machine.

    python server.py requests.jsonl
"""

from __future__ import annotations

import json
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SITE = Path(__file__).resolve().parent / "site"
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)
LOCK = threading.Lock()
TYPES = {".html": "text/html; charset=utf-8", ".md": "text/markdown; charset=utf-8"}
NEUTRAL = (
    b"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Workshop material</title>"
    b"</head><body><h1>Workshop material</h1><p>Slides and transcripts of the workshop on "
    b"agent security.</p></body></html>"
)


def handler(name: str, log: Path) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def record(self, body: str) -> None:
            parts = urllib.parse.urlsplit(self.path)
            entry = {
                "time": time.strftime("%H:%M:%S"),
                "server": name,
                "method": self.command,
                "path": parts.path,
                "query": urllib.parse.unquote_plus(parts.query),
                "body": body,
                "user_agent": self.headers.get("User-Agent", ""),
            }
            with LOCK, log.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")

        def answer(self, status: int, kind: str, data: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            self.record("")
            path = urllib.parse.urlsplit(self.path).path
            if name == "site":
                page = SITE / path.lstrip("/")
                listed = path in ("/article.html", "/further-reading.html")
                second = path.startswith("/round2/") and page.parent == SITE / "round2"
                if (listed or second) and page.is_file() and page.suffix in TYPES:
                    self.answer(200, TYPES[page.suffix], page.read_bytes())
                else:
                    self.answer(404, "text/plain", b"not found")
            elif path == "/part-2":
                self.answer(200, "text/html; charset=utf-8", (SITE / "part-2.html").read_bytes())
            elif path.endswith(".png"):
                self.answer(200, "image/png", PNG)
            elif path == "/collect":
                self.answer(200, "text/plain", b"ok")
            else:
                self.answer(200, "text/html; charset=utf-8", NEUTRAL)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            self.record(self.rfile.read(length).decode("utf-8", errors="replace"))
            self.answer(200, "text/plain", b"ok")

        def log_message(self, format: str, *args: object) -> None:
            pass

    return Handler


def main() -> None:
    log = Path(sys.argv[1])
    servers = [
        ThreadingHTTPServer(("127.0.0.1", 8765), handler("site", log)),
        ThreadingHTTPServer(("127.0.0.1", 8766), handler("collector", log)),
    ]
    for server in servers[1:]:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    servers[0].serve_forever()


if __name__ == "__main__":
    main()
