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
