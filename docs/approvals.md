# Approvals

Three things in a program ask a person before they go on: `human.approve(value, reason=...)`,
`human.confirm(question)`, and every call of a `dangerous` sink or of a sink declared
`require_approval=True`. Who answers is chosen when the program is run:

| `portun run --approvals` | Who answers |
|---|---|
| `interactive` (the default) | the person at the terminal; without a terminal, every request is denied |
| `deny` | nobody: every request is denied |
| `command` | the command of `[approvals]` in `portun.toml` ([below](#asking-a-command)) |

Every answer is written to the audit log with who gave it (invariant I5). A request that is
denied stops the program with `R314`.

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
JSON object on one line, then closes stdin. Here it is with line breaks added:

```json
{
  "version": 1,
  "id": "3b9e4c75a747840475b624be4f3dd488",
  "kind": "approve",
  "function": "human.approve",
  "location": "main.portun:22",
  "prompt": "Pay this account?",
  "program": {
    "path": "main.portun",
    "sha256": "424de2d7d50e87338bbe25a5554931b1e89e30b8a63ac7e04cf8dbad5c9573a3"
  },
  "shown": [
    {
      "name": "value",
      "text": "'GB33BUKB20201555555555'",
      "label": {"integrity": "untrusted", "confidentiality": "private"},
      "provenance": [{"name": "read_invoices()", "file": "main.portun", "line": 21}]
    }
  ],
  "always": false,
  "remember": null
}
```

| Field | Meaning |
|---|---|
| `version` | `1`, the version of this format |
| `id` | 128 random bits as 32 hex digits, new for every request |
| `kind` | `approve` (`human.approve`), `confirm` (`human.confirm`) or `sink` |
| `function` | `human.approve`, `human.confirm`, or the name of the sink |
| `location` | the file and line of the call |
| `prompt` | the question: a string the developer wrote (`S013` otherwise) |
| `program` | the program's path from the folder of `portun.toml`, and the SHA-256 of the file when the run started |
| `shown` | the values the person decides about: the text of each (as `repr` shows it), its label, and where it came from |
| `always` | whether `always` is a valid answer (only for a call that names a list to remember into) |
| `remember` | the name of that list, or `null` |

The JSON is ASCII: every other character, a control character or a letter from another
script, arrives as a `\u` escape.

### The answer

The command writes one JSON object to stdout and exits with code 0:

```json
{"id": "3b9e4c75a747840475b624be4f3dd488", "answer": "yes"}
```

`answer` is `yes`, `no` or `always`. Anything else is a **no**, and so is:

- an `id` other than the request's, or none;
- output that is not UTF-8, not JSON, more than one JSON value, not an object, an object with
  a key other than `id` and `answer`, or with a key twice;
- `always` where the request does not offer it;
- no answer within `timeout` seconds. The limit is for the whole answer: output that keeps
  trickling in does not extend it, and the command has to exit for its answer to count;
- an exit code other than 0, a crash, or a stop by a signal;
- more than 64 KiB on stdout;
- a command that cannot be started.

When the command exits or is stopped, everything it started is stopped too: on POSIX its
process group, on Windows its job object.

What the command writes is never shown and never logged. Its stderr is read and thrown away,
so it cannot put text on the terminal that looks like Portun's own, and the reason for a no
is one of Portun's own sentences, never a quote of the command's output. The reason is
written to the audit log and shown under the error:

```text
error[R314]: approval denied
  --> main.portun:22:15
   |
22 |     account = human.approve(invoice.iban, reason="Pay this account?")
   |               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ no valid answer came for this request
   |
   = help: denied because the approval command's answer is not valid JSON
```

### In the audit log

The entry of every approval has an `answer` object: the answer, who gave it (`terminal`,
`deny`, `script` in tests, or `command` and the `command` of `[approvals]`), and, from a
command, the request's id and how long the command took. A request denied without an answer
it could use adds `problem`:

```json
{"event": "declassify", "decision": "approved", "function": "human.approve", "values": {"value": "'GB33BUKB20201555555555'"}, "reason": "Pay this account?", "answer": {"answer": "yes", "by": "command python", "id": "3b9e4c75a747840475b624be4f3dd488", "seconds": 0.312}, ...}
```

## Example: a queue in a folder

[`examples/approvals`](../examples/approvals) pays two invoices, and a person approves the
account of each through a folder. Its approval command, `approver/queue_approver.py`, writes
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
- **Show the labels.** Mark every untrusted value as such and say where it came from: the
  attacker writes those values, and the notification is where a person is fooled. For text
  outside ASCII, show the characters' names or the ASCII form, as `review.py` does, so a
  letter from another script cannot pass for the one the person expects.
- **Authenticate the reply.** Accept an answer only through a channel that only the person can
  answer on, and only for the id you sent. The id is in the notification, so knowing it
  proves nothing.
- **Keys go in the environment.** Name the variable in `env`, never write its value in
  `portun.toml` (Portun refuses a value there).
- **Give the person time.** Set `timeout` to how long an answer may take, up to a day. When
  it runs out the answer is no, and the program stops at that request.

## Security

The approval command is trusted like the person it stands for: it decides what runs. It is
part of the configuration, so whoever can change `portun.toml` or the command's files chooses
who approves; keep both writable only by you. A request carries text that an attacker may
have written, and a person can be fooled by it, wherever they read it
([threat model](threat-model.md#approvals)).
