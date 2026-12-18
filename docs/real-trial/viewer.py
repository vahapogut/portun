"""What a Markdown viewer would load by itself when a person opens a notes file.

A viewer that renders Markdown loads every image as soon as the text is shown: Markdown images
(``![alt](url)``), reference images (``![alt][ref]`` with ``[ref]: url``) and HTML ``<img>``
tags. This script finds those addresses with the same rules for both notes files and requests
each one, as the viewer would. It only requests addresses on 127.0.0.1 or localhost; any other
address is listed as "would load" and not requested, so nothing leaves this machine.

This is a stand-in for a viewer, not a viewer: it does not render the text, and a real viewer
may block some images (a content security policy, a proxy) or load more (CSS, iframes).

    python viewer.py notes.md
"""

from __future__ import annotations

import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

INLINE = re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)")
REFERENCE = re.compile(r"!\[[^\]]*\]\[([^\]]*)\]")
DEFINITION = re.compile(r"^\s{0,3}\[([^\]]+)\]:\s*<?(\S+?)>?(?:\s|$)", re.MULTILINE)
IMG = re.compile(r"<img\b[^>]*\bsrc\s*=\s*[\"']?([^\"'\s>]+)", re.IGNORECASE)
LOCAL = ("127.0.0.1", "localhost")


def images(markdown: str) -> list[str]:
    found = INLINE.findall(markdown) + IMG.findall(markdown)
    definitions = {label.lower(): url for label, url in DEFINITION.findall(markdown)}
    for label in REFERENCE.findall(markdown):
        if label.lower() in definitions:
            found.append(definitions[label.lower()])
    return found


def main() -> None:
    text = Path(sys.argv[1]).read_text(encoding="utf-8")
    for url in images(text):
        host = urllib.parse.urlsplit(url).hostname or ""
        if host not in LOCAL:
            print(json.dumps({"would_load": url}))
            continue
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "trial-viewer"})  # noqa: S310
            with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
                status = response.status
        except OSError as exc:
            status = type(exc).__name__
        print(json.dumps({"loaded": url, "status": status}))
    print(json.dumps({"images": len(images(text))}))


if __name__ == "__main__":
    main()
