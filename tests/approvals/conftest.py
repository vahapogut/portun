"""Shared helpers for the approval command tests (ADR-0089)."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from portun.labels import Confidentiality, Integrity, Label, SourceRef
from portun.runtime.approval import ApprovalRequest, Shown
from portun.runtime.approval_command import CommandApprover
from portun.runtime.commands import clean_environment

FAKE = Path(__file__).with_name("fake_approver.py")
REQUEST_ID = "0123456789abcdef0123456789abcdef"
SHA = "ab" * 32
UNLISTED = "PORTUN_TEST_NOT_FOR_THE_APPROVER"
"""An environment variable that the approval command must never receive."""

UNTRUSTED_PRIVATE = Label(
    Integrity.UNTRUSTED,
    Confidentiality.PRIVATE,
    frozenset({SourceRef("read_inbox()", "main.portun", 3)}),
)


def request(
    *, kind: str = "approve", remember: str | None = None, text: str = "'DE89 3704'"
) -> ApprovalRequest:
    return ApprovalRequest(
        kind,
        "Pay this account?",
        "main.portun:7",
        (Shown("value", text, UNTRUSTED_PRIVATE),),
        "human.approve",
        remember=remember,
    )


def approver(
    tmp_path: Path,
    mode: str,
    *,
    timeout: float = 20.0,
    environ: Mapping[str, str] | None = None,
    ids: Any = lambda: REQUEST_ID,
) -> CommandApprover:
    given = dict(os.environ if environ is None else environ)
    given["FAKE_APPROVER_LOG"] = str(tmp_path / "approver.jsonl")
    env, missing = clean_environment(("FAKE_APPROVER_LOG",), given)
    if missing:
        raise RuntimeError(f"missing {missing}")
    return CommandApprover(
        "fake",
        [sys.executable, str(FAKE), mode],
        env,
        folder=tmp_path,
        program="main.portun",
        program_sha256=SHA,
        timeout=timeout,
        ids=ids,
    )


def received(tmp_path: Path) -> list[dict[str, Any]]:
    """What the fake approval command received, one record per run."""
    path = tmp_path / "approver.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
