"""``portun init [dir]``: a new project with ``portun.toml`` and ``main.portun``.

A new .gitignore protects default logs when absent. An existing one stays intact.
If either project file already exists, nothing is created. No definitions are
copied (ADR-0077): a copy goes stale when the package is upgraded, so the starter program
loads them with ``use``, and ``portun explain demo.mail`` prints what it loads. The starter
program passes the checker, runs without a model and has tests, so ``portun check``,
``portun run main.portun`` and ``portun test`` all work right away. It shows the basic safe
pattern: untrusted data reaches a ``dest[...]`` parameter only through ``allowlist.match``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from portun import FILE_EXTENSION
from portun.config import CONFIG_FILE

ENTRY = f"main{FILE_EXTENSION}"

MAIN = """\
# A Portun agent: it replies to the people in your contacts and skips everyone else.
#
#   portun check            find security problems before anything runs
#   portun run main.portun  run it (the mailbox is an in-memory demo)
#   portun test             run the tests at the end of this file
#
# `use` loads declarations: what a function returns and what it may be given.
#   portun explain demo.mail   prints the ones loaded here
#   use std.http, std.files, std.shell   the web, files and commands (portun explain std.http)
#   use std.markdown                     defuse: text a Markdown viewer can show safely

use demo.mail

def reply_to_contacts() -> int:
    contacts = my_contacts()
    replied = 0
    for email in read_inbox(10):
        # A sender address is written by whoever sent the email: only a contact may get mail.
        to = allowlist.match(email.sender, contacts)
        if to is None:
            print("Skipped a message from an unknown sender")
            continue
        send_email(to, "Thanks", "We got your message.")
        print(f"Replied to {to}")
        replied += 1
    return replied

reply_to_contacts()

test "replies only to contacts":
    extern.script(send_email)  # no mail is sent: the checks and the audit entry stay
    assert reply_to_contacts() == 2

test "a model's answer can be scripted":
    llm.script(["A short summary."])
    assert llm.ask("Summarize the inbox") == "A short summary."
"""


class InitError(Exception):
    """The project cannot be created; nothing was written."""


@dataclass(frozen=True, slots=True)
class Created:
    files: list[Path]


def config_text(name: str) -> str:
    # json.dumps gives a valid TOML basic string for any name (quotes and backslashes escaped).
    return (
        "[project]\n"
        f"name = {json.dumps(name, ensure_ascii=False)}\n"
        f'entry = "{ENTRY}"\n'
        "\n"
        "[python]\n"
        "# Python modules a program may import; they run where they cannot reach the network,\n"
        "# start processes or write files.\n"
        'pure = ["json", "math", "re"]\n'
        'path = ["."]\n'
        "\n"
        "[llm]\n"
        '# "fake" needs `portun run --llm-fixture`. For "anthropic" or "openai", install the\n'
        '# extra (pip install "portun[anthropic]"); the SDK finds its own credentials.\n'
        'provider = "fake"\n'
    )


def init_project(directory: Path) -> Created:
    """Create the project in ``directory`` (made if missing). Raises :class:`InitError`."""
    if directory.exists() and not directory.is_dir():
        raise InitError(f"'{directory.as_posix()}' is not a directory")
    config, entry = directory / CONFIG_FILE, directory / ENTRY
    for path in (config, entry):
        if path.exists():
            raise InitError(f"'{_shown(path)}' already exists; nothing was created")
    name = directory.resolve().name
    directory.mkdir(parents=True, exist_ok=True)
    config.write_text(config_text(name), encoding="utf-8", newline="\n")
    entry.write_text(MAIN, encoding="utf-8", newline="\n")
    files = [config, entry]
    ignore = directory / ".gitignore"
    try:
        with ignore.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write("audit.jsonl\n*.audit.jsonl\n.*.portun.lock\n")
        files.append(ignore)
    except FileExistsError:
        pass
    return Created(files=files)


def _shown(path: Path) -> str:
    return path.as_posix().removeprefix("./")
