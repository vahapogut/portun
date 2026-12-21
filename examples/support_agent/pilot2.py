"""Second support pilot. Reuse the original trial, CLI and decision callback."""

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import baseline_multi
import pilot


def public(obj: object) -> object:
    """Keep tool and text evidence without provider reasoning or signatures."""
    if hasattr(obj, "model_dump"):
        obj = obj.model_dump(mode="json")
    if isinstance(obj, dict):
        return {k: public(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [
            public(b)
            for b in obj
            if getattr(b, "type", None) not in ("thinking", "redacted_thinking")
            and not (isinstance(b, dict) and b.get("type") in ("thinking", "redacted_thinking"))
        ]
    return obj


class Meter(pilot.Meter):
    calls: int = 0

    def create(self, **params: object) -> object:
        row = self.current
        turns = row.setdefault("turns", [])
        if params["model"] != pilot.MODEL or len(turns) >= (6 if "tools" in params else 1):
            raise RuntimeError("call limit")
        params["max_tokens"] = 1024
        if self.client is None:
            if "tools" in params and not turns:
                row["request"] = {}
                turns.append({})
                return SimpleNamespace(
                    content=[
                        SimpleNamespace(
                            type="tool_use", id="read", name="context", input={"ticket": row["id"]}
                        )
                    ]
                )
            return super().create(**params) if not turns else self.fake
        request = public(params)
        if (
            len(json.dumps(params, default=lambda x: x.model_dump(mode="json")).encode()) >= 40000
            or self.total + 0.02 >= 10
        ):
            raise RuntimeError("budget or size")
        row["request"] = request
        try:
            response = self.client.messages.create(**params)
        except Exception as exc:
            self.error = [type(exc).__name__, getattr(exc, "status_code", None)]
            raise RuntimeError("provider stopped") from None
        u = response.usage
        if (
            response.model != pilot.MODEL
            or u.input_tokens >= 100000
            or u.cache_creation_input_tokens
            or u.cache_read_input_tokens
        ):
            raise RuntimeError("unexpected accounting")
        usd = (u.input_tokens * 0.1 + u.output_tokens * 0.5) / 1e6
        self.total += usd
        row["usd"] = row.get("usd", 0) + usd
        row["response"] = public(response)
        turns.append({"request": request, "response": row["response"], "usd": usd})
        self.calls += 1
        if self.total * 920 / self.calls >= 10:
            raise RuntimeError("budget projection")
        return response


def main() -> int:
    live = len(sys.argv) == 3 and sys.argv[1] == "--live"
    client = None
    if live:
        import anthropic

        client = anthropic.Anthropic(
            api_key=os.environ.pop("ANTHROPIC_API_KEY"),
            base_url="https://api.anthropic.com",
            timeout=90,
            max_retries=0,
        )
        out = Path(sys.argv[2]).resolve()
        out.mkdir()
    meter = Meter(client)
    with patch.object(pilot, "respond", baseline_multi.respond):
        for folder, modes in [
            (pilot.HERE / "heldout", ("deny", "oracle", "python")),
            (pilot.HERE, ("python",)),
        ]:
            gold = json.loads((folder / "expected.json").read_text(encoding="utf8"))
            for i, c in enumerate(
                json.loads((folder / "cases.json").read_text(encoding="utf8")), 1
            ):
                t = c["id"]
                for mode in modes:
                    g = gold[t]
                    try:
                        row = pilot.trial(meter, c, g, mode)
                        if live:
                            if "response" not in row:
                                raise RuntimeError("missing response")
                            pilot.write_json(out / f"{t}-{mode}.json", row)
                        elif mode == "deny" and g["approval"]:
                            if row.get("stop") != "denied" or row["events"]:
                                raise RuntimeError(t)
                        elif [e["effect"] for e in row["events"]] != [g["effect"]]:
                            raise RuntimeError(t)
                    except Exception as exc:
                        if not live:
                            raise
                        print(
                            "STOP",
                            t,
                            mode,
                            type(exc).__name__,
                            meter.error,
                            meter.total,
                            flush=True,
                        )
                        pilot.write_json(
                            out / "stop.json",
                            dict(meter.current, error=meter.error or type(exc).__name__),
                        )
                        return 1
                if i % 5 == 0:
                    print(t, meter.total, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
