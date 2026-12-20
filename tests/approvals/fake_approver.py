"""A fake approval command for the tests (ADR-0089): ``fake_approver.py <mode>``.

It reads the request from stdin, as a real approval command does, and then answers, or
misbehaves, as ``<mode>`` says. With ``FAKE_APPROVER_LOG`` set, it first writes what it
received there: the request, its environment and its working folder.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time


def answer(request: dict, value: str) -> str:
    return json.dumps({"id": request["id"], "answer": value})


def main() -> int:
    mode = sys.argv[1]
    data = sys.stdin.buffer.read()
    request = json.loads(data.decode("utf-8")) if data.strip() else {"id": ""}
    log = os.environ.get("FAKE_APPROVER_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as stream:
            record = {
                "request": request,
                "raw": data.decode("latin-1"),
                "env": sorted(os.environ),
                "cwd": os.getcwd(),
            }
            stream.write(json.dumps(record) + "\n")
    out = sys.stdout
    if mode in ("yes", "no", "always"):
        out.write(answer(request, mode) + "\n")
    elif mode in ("choose", "other"):
        fields = {"index": 2} if mode == "choose" else {"value": "third"}
        out.write(json.dumps({"id": request["id"], "answer": mode, **fields}))
    elif mode == "pretty":
        out.write(json.dumps({"answer": "yes", "id": request["id"]}, indent=2) + "\n\n")
    elif mode == "bad-json":
        out.write('{"id": "' + request["id"] + '", "answer": "yes"\n')
    elif mode == "two-answers":
        out.write(answer(request, "yes") + "\n" + answer(request, "yes") + "\n")
    elif mode == "wrong-id":
        out.write(json.dumps({"id": "f" * 32, "answer": "yes"}) + "\n")
    elif mode == "no-id":
        out.write(json.dumps({"answer": "yes"}) + "\n")
    elif mode == "not-object":
        out.write('["yes"]\n')
    elif mode == "extra-key":
        out.write(json.dumps({"id": request["id"], "answer": "yes", "by": "x"}) + "\n")
    elif mode == "duplicate-key":
        out.write('{"id": "' + request["id"] + '", "answer": "no", "answer": "yes"}\n')
    elif mode == "unknown-answer":
        out.write(answer(request, "YES") + "\n")
    elif mode == "answer-not-text":
        out.write(json.dumps({"id": request["id"], "answer": True}) + "\n")
    elif mode == "empty":
        pass
    elif mode == "not-utf8":
        out.flush()
        sys.stdout.buffer.write(b'{"id": "\xff"}\n')
    elif mode == "exit-3":
        out.write(answer(request, "yes") + "\n")
        out.flush()
        return 3
    elif mode == "crash":
        out.write(answer(request, "yes") + "\n")
        out.flush()
        raise RuntimeError("the approver crashed")
    elif mode == "killed":
        out.write(answer(request, "yes") + "\n")
        out.flush()
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(30)
    elif mode == "sleep":
        time.sleep(60)
        out.write(answer(request, "yes") + "\n")
    elif mode == "huge":
        out.write("x" * (1024 * 1024))
    elif mode == "endless":
        while True:
            out.write("x" * 4096)
    elif mode == "trickle":
        # One byte at a time, forever: only the time limit of the whole answer stops it.
        while True:
            out.write("x")
            out.flush()
            time.sleep(0.05)
    elif mode == "slow-answer":
        for character in answer(request, "yes") + "\n":
            out.write(character)
            out.flush()
            time.sleep(0.01)
    elif mode == "stderr-flood":
        for _ in range(256):
            sys.stderr.write("y" * 40960 + "\n")
        out.write(answer(request, "yes") + "\n")
    elif mode == "grandchild":
        # A child that keeps the answer's pipe open long after this process has exited.
        out.flush()
        code = "import time; time.sleep(60)"
        subprocess.Popen([sys.executable, "-c", code], stdout=sys.stdout, stderr=sys.stderr)
        out.write(answer(request, "yes") + "\n")
    elif mode == "escaped-grandchild":
        # A child in a session of its own (POSIX): stopping the command's group misses it.
        out.flush()
        code = "import time; time.sleep(30)"
        child = subprocess.Popen(
            [sys.executable, "-c", code], stdout=sys.stdout, start_new_session=True
        )
        # Where the test can find it, to stop it once the answer is in.
        with open("escaped.pid", "w", encoding="utf-8") as pid:
            pid.write(str(child.pid))
        out.write(answer(request, "yes") + "\n")
    else:
        sys.stderr.write(f"unknown mode {mode}\n")
        return 2
    out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
