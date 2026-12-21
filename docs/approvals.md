# Approvals

The program asks a person when it calls `human.approve`, `human.confirm`, `human.choose`,
a `dangerous` sink or any sink declared with `require_approval=True`.
Choose who answers when you run it.

| `portun run --approvals` | Who answers |
|---|---|
| `interactive` (the default) | the person at the terminal; without a terminal, every request is denied |
| `deny` | nobody: every request is denied |
| `command` | the command of `[approvals]` in `portun.toml` ([below](#asking-a-command)) |

Every answer is written to the audit log with who gave it (invariant I5). A denial stops
the program with `R314` except for `human.confirm`, which returns `False`.

A program can also ask less often: values a person has already decided about go in a
[named list](#named-lists), and a person who answers [always](#always) adds a value to one.

## Permission to publish

Approving a private address for delivery keeps it private. To ask separately for
permission to disclose a value, use `human.approve(value, reason="Post publicly?", publish=True)`.
The terminal and the example reviewer show **This makes the value public**.
A yes produces a trusted public copy and records `"made_public": true` in the audit.
A no stops the program. A remembered list remains private. Use literal `True`
when the result must reach a public sink. The checker treats a computed trusted
boolean as potentially false. A confirmation returns a public yes or no.

## Choosing a value

When several contacts could be the recipient, ask the person to pick one.

```portun
use demo.mail
to = human.choose(my_contacts(), reason="Who should receive this?", other=True)
send_email(to, "Meeting", "See you at noon.")
```

Enter the number printed next to a row, starting at **1**. With `other=True`, enter
`o` and then type a value at the separate prompt. Press Enter without a number to
deny. Both input and the menu display must be terminals for interactive selection.

The list may be untrusted or private. Each row shows its escaped string, the list's
label and sources, and warnings for letters outside ASCII. Read those warnings before
choosing. The selected or typed string becomes trusted and retains the list’s confidentiality. Support for `publish` on choices is planned for a later release. The reason must
be trusted (`S013`) and so must the boolean `other` (`S024`, default `False`).
A menu takes 1 to 100 strings, each up to 4096 characters and together up to 16384.
An empty or oversized menu stops the program. Portun refuses blank answers, control and
format characters, combining marks and invisible fillers, whether typed or selected.
Use precomposed letters where possible. Typed answers have the same 4096-character limit.
A missing or invalid choice stops the program with `R314`.

The `declassify` event records every displayed option and its provenance, plus the selected
string and the row number or `other`. These values are logged in full even without
`--audit-content`. Protect the log as you would the contact list. A menu refused before
display records the option count. Support for `human.choose(..., remember="list")` is
planned for a later release.

## Asking a command

A person is not always at the terminal when a program runs: it may run on a schedule, on a
server, or in a session that nobody watches. With `--approvals command`, Portun hands every
request to a command, which can put it in front of a person wherever they are and bring their
answer back ([ADR-0089](DECISIONS.md)).

```toml
[approvals]
command = "python"
args = ["approver/queue_approver.py", "queue"]
env = ["PUSH_TOKEN"]
timeout = 600
```

| Key | Meaning |
|---|---|
| `command` | the program to start: a bare name is looked up in the absolute folders of `PATH`, never in the current folder; a path is relative to the folder of `portun.toml` |
| `args` | its arguments (default: none) |
| `env` | names of environment variables it gets, never their values (default: none) |
| `timeout` | seconds it has to answer one request, from 1 to 86400 (default: 300) |

The command is found and started by the rules of an MCP server's command
([MCP tools](mcp.md#configuring-a-server)). It runs in the folder of `portun.toml`, with
`PATH`, the few variables a process needs to start, and the variables `env` names: nothing
else of Portun's environment, so a key for another tool never reaches it. If the command is
not found, or a variable that `env` names is not set, nothing runs (exit code 2):

```bash
portun run examples/approvals/main.portun --approvals command
```

The other modes ignore `[approvals]`, and a program that asks nothing never starts the
command.

### The request

The command is started once for every request. Portun writes the request to its stdin as one
JSON object on one line, then closes stdin. Here it is with line breaks added, for an invoice
whose account has the Cyrillic letter U+0412 in place of the Latin B:

```json
{
  "version": 6,
  "id": "bb9d35cc93d4998191958a283d2443fb",
  "kind": "approve",
  "publish": false,
  "function": "human.approve",
  "location": "main.portun:26",
  "prompt": "Check the account, order and amount in cents. Pay this invoice?",
  "program": {
    "path": "main.portun",
    "sha256": "e524489cf31711694e4de1f2f23cc3a2e20676cc0a4bb68ba1097708cae39a98"
  },
  "shown": [
    {
      "name": "value",
      "text": "Invoice(payee='Acme Hosting', iban='GB33\u0412UKB20201555555555', invoice_id='INV-2', currency='EUR', amount_cents=480000)",
      "label": {"integrity": "untrusted", "confidentiality": "private"},
      "provenance": [{"name": "read_invoices()", "file": "main.portun", "line": 22}],
      "warnings": [
        {
          "kind": "outside_ascii",
          "message": "characters outside ASCII, which can look like other letters",
          "characters": [{"code": "U+0412", "name": "CYRILLIC CAPITAL LETTER VE"}],
          "ascii": "Invoice(payee='Acme Hosting', iban='GB33\\u0412UKB20201555555555', invoice_id='INV-2', currency='EUR', amount_cents=480000)"
        }
      ]
    }
  ],
  "always": false,
  "remember": null,
  "plan": null
}
```

| Field | Meaning |
|---|---|
| `version` | `6`, the version of this format |
| `publish` | required boolean for `approve` only. Show “This makes the value public” before accepting `true`. Reject a missing or invalid flag. |
| `id` | 128 random bits as 32 hex digits, new for every request |
| `kind` | `approve` (`human.approve`), `confirm` (`human.confirm`), `choose` (`human.choose`), `sink`, or `plan` (a plan that `portun plan` asks to run) |
| `function` | `human.approve`, `human.confirm`, `human.choose`, the name of the sink, or `portun plan` |
| `location` | the file and line of the call |
| `prompt` | the question: a string the developer wrote (`S013` otherwise) |
| `program` | the program's path from the folder of `portun.toml`, and the SHA-256 of the file when the run started |
| `shown` | the values the person decides about: the text of each (as `repr` shows it), its label, where it came from, and its `warnings` |
| `other` | only on `choose`, whether the person can enter a value |
| `always` | whether `always` is a valid answer (only for a call that names a list to remember into) |
| `remember` | the name of that list, or `null` |
| `plan` | for a request of kind `plan`, the plan: see [Plans](#plans); `null` for every other kind |

The JSON is ASCII: every other character, a control character or a letter from another
script, arrives as a `\u` escape.

#### Warnings

A letter from another script can look exactly like the one a person expects: the account
above reads `GB33BUKB20201555555555` on a screen. Under such a value the terminal names every
character outside ASCII and repeats the value in ASCII ([ADR-0069](DECISIONS.md)), and the
request carries the same warning, made by the same function, in the value's `warnings`
([ADR-0091](DECISIONS.md)):

| Field | Meaning |
|---|---|
| `kind` | `outside_ascii`, the only kind so far |
| `message` | the sentence the terminal writes over the characters |
| `characters` | each distinct character outside ASCII, in the order it first appears: its code point, and its Unicode name or `null` when Unicode has none |
| `ascii` | the value with every character outside ASCII written as a backslash escape |

A value in ASCII has no warnings (`[]`). Warnings do not depend on the label: a trusted list
can hold a look-alike as well as a mail can. Show them with the value, wherever the command
puts it in front of a person, as `approver/review.py` does:

```text
  value [UNTRUSTED, private]: Invoice(payee='Acme Hosting', iban='GB33ВUKB20201555555555', invoice_id='INV-2', currency='EUR', amount_cents=480000)
    warning: characters outside ASCII, which can look like other letters:
      U+0412 CYRILLIC CAPITAL LETTER VE
    in ASCII: Invoice(payee='Acme Hosting', iban='GB33\u0412UKB20201555555555', invoice_id='INV-2', currency='EUR', amount_cents=480000)
    from read_invoices() (main.portun:22)
```

#### Plans

`portun plan` asks whether a plan that a model wrote may run, before anything runs
([plans](plans.md), [ADR-0096](DECISIONS.md)). Its request has the kind `plan`, the prompt
`Run this plan?`, no shown values, and the plan:

```json
{
  "text": "use \"tools.portun\"\nsend_email(\"bob@example.com\", \"Summary\", \"text\")\n",
  "sha256": "88be3b199593705c87da5332001adb1b5fcd5fabc1dee695328da03c0077e60e",
  "request": {"text": "Email the summary to bob@example.com.", "origin": "the command line"},
  "summary": {
    "sinks": [{"function": "send_email", "kind": "external", "asks": false, "lines": [2]}],
    "values": [
      {
        "line": 2,
        "function": "send_email",
        "parameter": "to",
        "argument": "\"bob@example.com\"",
        "origins": [
          {
            "text": "\"bob@example.com\"",
            "line": 2,
            "why": "word for word in the request",
            "excerpts": ["Email the summary to \u00abbob@example.com\u00bb."]
          }
        ]
      }
    ],
    "human_approve": 0,
    "human_confirm": 0,
    "human_choose": 0,
    "limits": {"max_sink_calls": 10, "max_llm_calls": 25, "max_steps": 10000}
  }
}
```

| Field | Meaning |
|---|---|
| `text` | the whole program that would run, the `use` line of the tools file first |
| `sha256` | the SHA-256 of `text`, the same as `program.sha256` |
| `request` | the request the plan was written for, and where it came from |
| `summary` | what the plan can do: the sinks it calls and on which lines (`asks` when a person is asked before each call), every value that reaches a parameter rule 5 guards and where it comes from, how many times it calls `human.approve`, `human.choose` and `human.confirm`, and the limits of `[plan]` |
| `excerpts` | in each origin of a value: for a value written in the request, the sentence of every place it is in, with the value between `«` and `»` and `...` for the parts of the request left out; empty for a value from anywhere else ([ADR-0097](DECISIONS.md)) |

Rule 5 checks that a value is in the request, not what the request says about it: a request
that says "never write to eve@evil.example" names that address too, and a plan may send to
it. The excerpts are how a person sees that, so show every one of them, escaped like any other
text of the request.

Show the whole text before asking, and answer no if its SHA-256 is not the one the request
names, as `approver/review.py` does. A plan is never offered **always**: it is approved for
one run. Each human call and sink approval during execution goes to the
command as a request of its own.

Version 6 adds `publish`. Upgrade custom approval commands before using 0.9.0.
Version 5 added `choose`, its `other` flag and the plan summary count `human_choose`.
Version 4 added the `excerpts` of the origins in the summary of a plan; version 3 added the
kind `plan` and the `plan` field and was never in a release; version 2 added `warnings`;
version 1 had none and was never in a release. A command should answer no to a request of a version
it does not know, as `review.py` does: such a request may lack what the person needs to see.

### A complete choice request

For a one-line `main.portun` ending in LF, the format is as follows.

```portun
human.choose(["Alice", "Bob"], reason="Recipient?", other=True)
```

```json
{
  "version": 6,
  "id": "49ea7304278b459e93493128dcd2c96b",
  "kind": "choose",
  "other": true,
  "function": "human.choose",
  "location": "main.portun:1",
  "prompt": "Recipient?",
  "program": {
    "path": "main.portun",
    "sha256": "98e49ed80c4e93babf3673d556ce59ca6a3bd520c025ff44e3ef64d49b2196a8"
  },
  "shown": [
    {
      "name": "1",
      "text": "'Alice'",
      "label": {
        "integrity": "trusted",
        "confidentiality": "public"
      },
      "provenance": [],
      "warnings": []
    },
    {
      "name": "2",
      "text": "'Bob'",
      "label": {
        "integrity": "trusted",
        "confidentiality": "public"
      },
      "provenance": [],
      "warnings": []
    }
  ],
  "always": false,
  "remember": null,
  "plan": null
}
```

Each `shown` name is the row number. A command returns a number, never a replacement
for the displayed string. To choose Bob, return this single object.

```json
{"id": "49ea7304278b459e93493128dcd2c96b", "answer": "choose", "index": 2}
```

Only when `other` is true may a command instead return a value the person entered.

```json
{"id": "49ea7304278b459e93493128dcd2c96b", "answer": "other", "value": "Carol"}
```

The index must be an integer in the displayed range. A boolean, zero, extra fields,
a mismatched id, or an unsolicited `other` is a denial. A menu never accepts `yes` or
`always`. Every request accepts an explicit `no`.

### The answer

The command writes one JSON object to stdout and exits with code 0:

```json
{"id": "a8d36ee24f2d847be79113967e3f24c8", "answer": "no"}
```

For requests other than `choose`, the only answers are `yes`, `no` and `always`.
Portun treats each of these errors as a **no** for every request kind.

- an `id` other than the request's, or none;
- output that is not UTF-8, not JSON, more than one JSON value, not an object, an object with
  a field outside the exact answer format, or with a key twice;
- `always` where the request does not offer it;
- no answer within `timeout` seconds. The limit is for the whole answer: output that keeps
  trickling in does not extend it, and the command has to exit for its answer to count;
- an exit code other than 0, a crash, or a stop by a signal;
- more than 64 KiB on stdout;
- a command that cannot be started.

When the command exits or is stopped, everything it started is stopped too: on POSIX its
process group, on Windows its job object.

The log records the decision and any chosen value. Raw output is discarded, including stderr,
so it cannot put text on the terminal that looks like Portun's own, and the reason for a no
is one of Portun's own sentences, never a quote of the command's output. The reason is
written to the audit log and shown under the error:

```text
error[R314]: approval denied
  --> main.portun:26:16
   |
26 |     approved = human.approve(invoice, reason="Check the account, order and amount in cents. Pay this invoice?")
   |                ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ no valid answer came for this request
   |
   = help: denied because the approval command's answer is not valid JSON
```

### In the audit log

The entry of every approval has an `answer` object: the answer, who gave it (`terminal`,
`deny`, `script` in tests, or `command` and the `command` of `[approvals]`), and, from a
command, the request's id and how long the command took. A request denied without an answer
it could use adds `problem`:

```json
{"event": "declassify", "decision": "approved", "function": "human.approve", "values": {"value": "Invoice(payee='Acme Hosting', iban='DE89370400440532013000', invoice_id='INV-1', currency='EUR', amount_cents=12000)"}, "reason": "Check the account, order and amount in cents. Pay this invoice?", "answer": {"answer": "yes", "by": "command python", "id": "ceebc22bf1866564ca297d1d9ab7aa47", "seconds": 0.125}, ...}
```

## Example: a queue in a folder

[`examples/approvals`](../examples/approvals) pays two invoices. The program checks the
payee, currency, invoice ID and amount in cents against the orders, and a person approves
the whole invoice through a folder. Its approval command, `approver/queue_approver.py`, writes
each request to `queue/requests/<id>.json` and waits for `queue/answers/<id>.json`;
`approver/review.py` shows the requests to a person and writes the answers. Run each in its
own terminal, from the root of the repository:

```bash
portun run examples/approvals/main.portun --approvals command
python examples/approvals/approver/review.py examples/approvals/queue
```

Nothing in the example uses the network.

## Answering from a phone

The queue shows the shape of every approval command: take the request, put it in front of a
person, wait, and print the answer. To answer from a phone, the command sends a notification
in place of the file and waits for the reply:

1. Read the request from stdin and keep its `id`.
2. Send a notification through the push service you chose, with the key from a variable that
   `env` names: the prompt, each value marked with its label, and the buttons Yes and No (and
   Always, if `always` is true).
3. Wait for the reply to this `id` on a channel that only the person can answer on.
4. Print `{"id": ..., "answer": ...}` and exit with code 0. Anything you are not sure of is
   `no`.

What to look after when you write one:

- **What leaves the machine.** The notification carries the values the person decides about,
  and they are often private (an account number, an address). Use a service you trust with
  them, or one you run yourself, and send no more than the person needs.
- **Show the labels and the warnings.** Mark every untrusted value as such and say where it
  came from: the attacker writes those values, and the notification is where a person is
  fooled. Show each value's `warnings` with it, as `review.py` does, so a letter from another
  script cannot pass for the one the person expects.
- **Authenticate the reply.** Accept an answer only through a channel that only the person can
  answer on, and only for the id you sent. The id is in the notification, so knowing it
  proves nothing.
- **Keys go in the environment.** Name the variable in `env`, never write its value in
  `portun.toml` (Portun refuses a value there).
- **Give the person time.** Set `timeout` to how long an answer may take, up to a day. When
  it runs out the answer is no, and the program stops at that request.

## Named lists

A program that pays invoices asks about every account, even the one it pays every month. A
named list keeps the values a person has already decided about in a file next to the
program, so the program asks only about new ones ([ADR-0090](DECISIONS.md)). The list is
named in `portun.toml`, with the path of its file from the folder of `portun.toml`:

```toml
[allowlists]
payees = "allow/payees.txt"
```

The file has one value per line:

```text
# Accounts we pay every month
DE89370400440532013000
GB33BUKB20201555555555
```

The program reads it with `allowlist.named("payees")`, a list of strings, and uses it as the
options of `allowlist.match` or `allowlist.filter`.

This snippet isolates the account check. A known account gives no authority to pay
an arbitrary amount. For order validation and approval of the whole transaction see
the [payment demo](../examples/approvals/README.md).

```portun
record Invoice:
    payee: str
    iban: str
    amount: float

extern python "payments":
    @source(untrusted, private)
    def read_invoices() -> list[Invoice]

    @sink(external, allow_untrusted_control=True)
    def pay(iban: dest[str], amount: float) -> None

for invoice in read_invoices():
    known = allowlist.match(invoice.iban, allowlist.named("payees"))
    if known is not None:
        pay(known, invoice.amount)
    else:
        account = human.approve(invoice.iban, reason="Pay this new account?", remember="payees")
        pay(account, invoice.amount)
```

The values of a named list are **trusted**, like a literal in the program: the developer
wrote them. They are **private**, because such lists hold people and accounts, so a list
cannot reach a `public` sink (I2). Reading a list lowers no label: the account comes from
the list through `allowlist.match`, by the same rules as options written in the program.

- The name is a string literal (`E208`) and one of `[allowlists]`
  ([`E220`](errors/E220.md)), so no data chooses which list a line reads.
- The path is relative to the folder of `portun.toml` and stays inside it: no absolute path
  and no `..`.
- Every list is read once, when the run starts. A value added to the file during a run
  counts from the next run.

### The file

- UTF-8 text, at most 1 MiB, one value per line.
- A line whose first character other than a space or a tab is `#` is a comment. A `#` after
  the first character is part of the value.
- Blank lines are ignored, and so are spaces and tabs at the end of a line, and a `\r` before
  the line break.
- A value may not start with a space or a tab, and may not contain a control character, an
  invisible character (such as U+200B ZERO WIDTH SPACE or U+202E RIGHT-TO-LEFT OVERRIDE), a
  character that looks like a space but is not U+0020 (such as U+00A0 NO-BREAK SPACE), or a
  private or unassigned one. A file with such a line is an error
  ([`E221`](errors/E221.md)), never read with the line left out.
- A value written twice counts once.
- A missing file is `E221`; an empty file is an empty list.

`portun check` reports `E220` and `E221` where a line reads or adds to the list, and so do
`portun run` (before anything runs), `portun test` and the language server. A list that no
line uses is not read for errors.

## Always

`human.approve(value, reason=..., remember="payees")` lets the person answer **always**:
the value is approved for this run, as with yes, and added to the end of the list's file, so
that the next run finds it in the list and does not ask. `remember` is a string literal
naming a list of `[allowlists]`, like `allowlist.named`.

At the terminal, a request that offers always shows a third answer:

```text
  a = allow, and add the value to payees for the runs after this one
allow? [y/N/a]
```

`a` or `always` answers always; `y` or `yes` answers yes; anything else is no. Without
`remember`, the prompt stays `allow? [y/N]` and `a` is a no. An approval command learns that
always is offered from the request's `always` and `remember` fields:

```json
{"version": 6, "id": "36bdafe1dc68066cb6ec8a8d4dc2e7d7", "kind": "approve", "publish": false, "function": "human.approve", "location": "main.portun:18", "prompt": "Pay this new account?", "program": {"path": "main.portun", "sha256": "b3d56bb9ffa814744b3cdc4eebe47ec2c18a973f48f76d240549d077a341c6bf"}, "shown": [{"name": "value", "text": "'GB33BUKB20201555555555'", "label": {"integrity": "untrusted", "confidentiality": "private"}, "provenance": [{"name": "read_invoices()", "file": "main.portun", "line": 13}], "warnings": []}], "always": true, "remember": "payees", "plan": null}
```

and answers `{"id": "36bdafe1dc68066cb6ec8a8d4dc2e7d7", "answer": "always"}`.

Before the file changes, the audit entry is written, with the list it names:

```json
{"event": "declassify", "decision": "approved", "function": "human.approve", "values": {"value": "'GB33BUKB20201555555555'"}, "reason": "Pay this new account?", "answer": {"answer": "always", "by": "command python", "id": "36bdafe1dc68066cb6ec8a8d4dc2e7d7", "seconds": 0.078}, "remembered_into": "payees", ...}
```

The new file is written next to the old one, with its mode, and renamed over it, so a reader
sees the old list or the new one and never half of each. A value already on the list is not
added twice.

Always is a **no**, with the reason shown under `R314` and written to the audit log, when
the value could not be read back from the file as itself:

- it is not a string, or it is empty;
- it has a line break, a control character or one of the hidden characters above;
- it starts or ends with a space, or starts with `#`;
- it would make the file larger than 1 MiB;
- the file is no longer a valid list, was removed, or cannot be written. When writing fails
  after the entry above, a second entry with the decision `failed` says so.

```text
error[R314]: approval denied
  --> main.portun:18:19
   |
18 |         account = human.approve(invoice.iban, reason="Pay this new account?", remember="payees")
   |                   ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ no valid answer came for this request
   |
   = help: denied because the value has a line break, so it cannot be added to payees
```

Portun writers lock a stable sibling file (`.NAME.portun.lock`) while reading,
merging and replacing the list. The empty lock file stays in place. Closing the file
releases the lock. Leave it in place while writers may be active. Editors and other
programs that ignore the lock can still overwrite changes. The filesystem must
support file locking and atomic replacement.

## Writing a program with named lists

For whoever writes the program, a person or a model:

- Put the values that a person has checked once (accounts, recipients, hosts) in a named list
  and match each untrusted value against it, instead of writing the values in the program or
  asking about every one.
- Match the whole value: `allowlist.match(invoice.iban, allowlist.named("payees"))`, not a
  part of it and not a value put together from several (`S016`).
- Ask a person only when the match finds nothing, and pass `remember` where a yes is likely
  to hold for the next run. Leave it out for one-off decisions.
- Pass the name of a list as a string literal; data never chooses the list.
- A named list is private: use it for destinations and choices, never as text sent to a
  `public` sink.

## Security

The approval command is trusted like the person it stands for: it decides what runs. It is
part of the configuration, so whoever can change `portun.toml` or the command's files chooses
who approves; keep both writable only by you. A request carries text that an attacker may
have written, and a person can be fooled by it, wherever they read it
([threat model](threat-model.md#approvals)).

The files of named lists are trusted in the same way: whoever can write one chooses where a
program may send, pay or write without asking. Keep them writable only by the people who may
approve, and review a change to one like a change to the program. An answer of always is a
standing yes: before giving it, check the value as carefully as one that will be used every
month.
