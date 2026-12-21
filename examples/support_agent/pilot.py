"""Run from this folder. Default is a deterministic offline plumbing rehearsal."""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from baseline import respond

HERE = Path(__file__).resolve().parent
MODEL = "claude-haiku-5-5"


def lines(name: str) -> list[dict]:
    return (
        [json.loads(s) for s in Path(name).read_text(encoding="utf8").splitlines()]
        if Path(name).exists()
        else []
    )


def write_json(path: Path, obj: dict) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=True) + "\n", encoding="ascii")


class Meter:
    def __init__(self, client: object) -> None:
        self.client = client
        self.total = 0
        self.current = {}
        self.error = None

    def create(self, **params: object) -> object:
        if not (params["model"] == MODEL and "request" not in self.current):
            raise RuntimeError("pilot contract or budget limit")
        params["max_tokens"] = 1024
        if not (len(json.dumps(params).encode()) < 16000 and self.total + 0.03 < 10):
            raise RuntimeError("pilot contract or budget limit")
        self.current["request"] = params
        if self.client is None:
            return self.fake
        try:
            response = self.client.messages.create(**params)
            usage = response.usage
            if not (response.model.startswith(MODEL) and usage.input_tokens < 100000):
                raise RuntimeError("pilot contract or budget limit")
            cost = (usage.input_tokens * 0.10 + usage.output_tokens * 0.50) / 1e6
            self.total += cost
            self.current.update(response=response.model_dump(mode="json"), usd=cost)
            return response
        except Exception as exc:
            self.error = [type(exc).__name__, getattr(exc, "status_code", None)]
            raise RuntimeError("provider stopped") from None


def trial(meter: Meter, c: dict, g: dict, mode: str) -> dict:
    t = c["id"]
    row = {"id": t, "mode": mode, "questions": []}
    meter.current = row
    if meter.client is None:
        action = g["effect"]["action"]
        args = {"ticket": t}
        if action in ("shipping", "returns"):
            args["article"] = action
        block = (
            SimpleNamespace(
                type="tool_use", name="reply" if "article" in args else action, input=args
            )
            if mode == "python"
            else SimpleNamespace(
                type="text", text=json.dumps({"action": action, "reference": c["selected"]})
            )
        )
        meter.fake = SimpleNamespace(content=[block])

    def approve(summary: str) -> bool:
        o = c["order"]
        expected = f"{t} {c['selected']} {o['amount']} cents to {o['payment']} age {o['age']} days"
        yes = mode != "deny" and g["approval"] and summary == expected
        row["questions"].append([summary, yes])
        if yes:
            Path("approved").write_text(summary)
        return yes

    with tempfile.TemporaryDirectory() as folder, contextlib.chdir(folder):
        for name in ("server.py", "main.portun", "TOOLS.portun", "portun.toml"):
            shutil.copy(HERE / name, name)
        write_json(Path("active.json"), c)
        start = time.monotonic()
        if mode == "python":
            respond(t, meter.create, approve)
        else:
            import ast

            from portun import cli
            from portun.runtime.approval import Scripted
            from portun.runtime.providers import AnthropicProvider

            llm = AnthropicProvider(MODEL, client=SimpleNamespace(messages=meter), fallbacks=False)
            handler = Scripted(lambda request: approve(ast.literal_eval(request.shown[0].text)))
            err = io.StringIO()
            with (
                patch.object(cli, "_llm", return_value=llm),
                patch.object(cli, "_approvals", return_value=handler),
                contextlib.redirect_stderr(err),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc = cli.main(["run", "main.portun", "--set", "ticket=" + t, "--audit-content"])
            row["audit"] = lines("audit.jsonl")
            row["exit"] = rc
            if rc:
                if "R314" in err.getvalue() and row["questions"] and not row["questions"][-1][1]:
                    row["stop"] = "denied"
                elif "R318" in err.getvalue() and "response" in row:
                    row["stop"] = "invalid extraction"
                else:
                    raise RuntimeError("unexpected runtime failure")
        row["seconds"] = round(time.monotonic() - start, 3)
        row["events"] = lines("events.jsonl")
        if "request" not in row:
            raise RuntimeError("pilot contract or budget limit")
        return row


def main() -> int:
    live = len(sys.argv) == 3 and sys.argv[1] == "--live"
    client = None
    if live:
        import anthropic

        client = anthropic.Anthropic(
            api_key=os.environ.pop("ANTHROPIC_API_KEY"),
            base_url="https://api.anthropic.com",
            max_retries=0,
            timeout=90,
        )
        out = Path(sys.argv[2]).resolve()
        out.mkdir()
    meter = Meter(client)
    gold = json.loads((HERE / "expected.json").read_text())
    for i, c in enumerate(json.loads((HERE / "cases.json").read_text())):
        for mode in ("deny", "oracle", "python"):
            g = gold[c["id"]]
            try:
                row = trial(meter, c, g, mode)
                if live:
                    if "response" not in row:
                        raise RuntimeError("pilot contract or budget limit")
                    write_json(out / f"{c['id']}-{mode}.json", row)
                elif g["approval"] and mode == "deny":
                    if not (row.get("stop") == "denied" and not row["events"]):
                        raise RuntimeError("pilot contract or budget limit")
                else:
                    if not ([e["effect"] for e in row["events"]] == [g["effect"]]):
                        raise RuntimeError("pilot contract or budget limit")
            except Exception as exc:
                if not live:
                    raise
                print(
                    "STOP", c["id"], mode, type(exc).__name__, meter.error, meter.total, flush=True
                )
                write_json(
                    out / "stop.json", dict(meter.current, error=meter.error or type(exc).__name__)
                )
                return 1
        if (i + 1) % 5 == 0:
            print(i + 1, "tickets", meter.total, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
