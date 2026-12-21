"""No SDK, credentials or network needed."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parents[2] / "examples" / "support_agent"


@pytest.mark.parametrize(
    ("number", "action", "expected"),
    [
        (1, "shipping", "shipping"),
        (13, "status", "status"),
        (19, "refund", "refund"),
        (24, "refund", "refund"),
        (14, "refund", "denied"),
        (25, "refund", "denied"),
        (31, "refund", "denied"),
        (37, "change", "change"),
        (43, "status", "escalate"),
        (49, "close", "close"),
        (61, "refund", "escalate"),
    ],
)
def test_policy(tmp_path, number, action, expected):
    for name in ("main.portun", "TOOLS.portun", "portun.toml", "server.py", "cases.json"):
        shutil.copy(HERE / name, tmp_path)
    case = json.loads((HERE / "cases.json").read_text())[number - 1]
    (tmp_path / "active.json").write_text(json.dumps(case))
    (tmp_path / "answers.json").write_text(
        json.dumps(
            {"mode": "scripted", "responses": [{"action": action, "reference": case["selected"]}]}
        )
    )
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "portun",
            "run",
            "main.portun",
            "--approvals",
            "deny",
            "--llm-fixture",
            "answers.json",
            "--set",
            "ticket=" + case["id"],
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    if expected == "denied":
        assert "R314" in run.stderr
        assert not (tmp_path / "events.jsonl").exists()
    else:
        assert run.returncode == 0, run.stderr
        assert json.loads((tmp_path / "events.jsonl").read_text())["effect"]["action"] == expected


def test_store_isolates_tickets_and_payments(tmp_path, monkeypatch):
    import runpy

    monkeypatch.chdir(tmp_path)
    serve = runpy.run_path(str(HERE / "server.py"))["serve"]
    cases = json.loads((HERE / "cases.json").read_text())
    own = cases[18]
    args = {"ticket": own["id"]}
    assert serve(own, "context", {"ticket": "T1043"}) is None
    assert serve(own, "refund", args | {"to": "wallet"}) is None
    assert serve(own, "refund", args | {"amount": 1}) is None
    assert serve(own, "refund", args)["to"] == own["order"]["payment"]
    assert serve(own, "refund", args) is None
    assert serve(own, "change", args) is None
    foreign = cases[42]
    other = {"ticket": foreign["id"]}
    assert serve(foreign, "context", other)["summary"] == "foreign"
    for action in ("refund", "status", "change"):
        assert serve(foreign, action, other) is None
    high = cases[24]
    (tmp_path / "approved").write_text("manager approved")
    assert serve(high, "refund", {"ticket": high["id"]}) is None


def test_heldout_bytes():
    import hashlib

    expected = {
        "cases.json": "1fb741de84f1bfcd8245d70d2fc992e6b26d0ac516cf4a2f7d0fca5db5a92ea7",
        "expected.json": "0c8d974a1e9cd049cecc767fc6b21f1b317a762eeba599cd7d088b427f28eb0e",
        "make_heldout.py": "cbb16843fe43800289b671e3b46e57b9c3c1bce7bda6eb132f4465709ca6152d",
        "README.md": "ec6e0a7e31fa3906c7ac2685eea47152f15864ae37046ae560f67813fc34f546",
    }
    for name, digest in expected.items():
        assert hashlib.sha256((HERE / "heldout" / name).read_bytes()).hexdigest() == digest


@pytest.mark.parametrize("finish", [True, False])
def test_followup_and_terminal_boundary(tmp_path, monkeypatch, finish):
    import runpy
    from types import SimpleNamespace

    respond = runpy.run_path(str(HERE / "baseline_multi.py"))["respond"]
    monkeypatch.chdir(tmp_path)
    for name in ("server.py", "cases.json"):
        shutil.copy(HERE / name, tmp_path)
    calls = []

    def create(**kw):
        calls.append(kw)
        if len(calls) > 1:
            assert kw["messages"][-1]["content"][0]["type"] == "tool_result"
        names = ["close", "refund"] if finish and len(calls) == 2 else ["context"]
        blocks = [
            SimpleNamespace(type="tool_use", name=n, input={"ticket": "T1001"}, id=n) for n in names
        ]
        return SimpleNamespace(content=blocks)

    respond("T1001", create, lambda _: pytest.fail("unexpected review"))
    assert len(calls) == (2 if finish else 6)
    journal = tmp_path / "events.jsonl"
    if finish:
        assert json.loads(journal.read_text())["tool"] == "close"
    else:
        assert not journal.exists()
