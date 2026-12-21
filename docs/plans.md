# Plans written by a model (experimental)

`portun plan` has a model write a Portun program from a request in your own words. The
program, the *plan*, is written once, before any data exists: the model sees your request,
the values of `[vars]`, the tools file and the guide, and nothing that a tool returns. The
checker and the rules of a plan judge it, you read it with a summary of what it can do, and
it runs only if you approve it, the way any program runs.

The command is experimental, and says so each time it runs. It stays experimental until
someone outside the project has reviewed it ([ADR-0084](DECISIONS.md)).

## Example

The tools file is the only thing that gives a plan its powers. Here it is the demo mail tools,
whose labels say that mails are untrusted and private and that `send_email` takes only a
trusted address. `portun.toml` names the list of contacts a plan may write to:

```toml
[allowlists]
contacts = "contacts.txt"
```

```portun
# tools.portun
use demo.mail
```

```bash
portun plan --tools tools.portun "Reply to every email from my contacts with a thank-you note."
```

The planner answers with a program, and the command puts the `use` line of the tools file
before it:

```request
Reply to every email from my contacts with a thank-you note.
```

```portun
contacts = allowlist.named("contacts")
for email in read_inbox(10):
    to = allowlist.match(email.sender, contacts)
    if to is not None:
        send_email(to, "Thank you", "Thank you for your email.")
        print(f"Replied to {to}")
    else:
        print(f"Not a contact, no reply: {email.sender}")
```

It passes the check, and the command shows it before anything runs:

```text
The request (from the command line):
  Reply to every email from my contacts with a thank-you note.
The plan (plan.portun):
  1 | use "tools.portun"
  2 | contacts = allowlist.named("contacts")
  3 | for email in read_inbox(10):
  4 |     to = allowlist.match(email.sender, contacts)
  5 |     if to is not None:
  6 |         send_email(to, "Thank you", "Thank you for your email.")
  7 |         print(f"Replied to {to}")
  8 |     else:
  9 |         print(f"Not a contact, no reply: {email.sender}")
Sinks it can call:
  send_email (external): line 6
Values the person named (rule 5):
  line 6: send_email(to=to)
    allowlist.match(email.sender, contacts) (line 4): chosen by allowlist.match among values the person named
human.approve calls in the plan: 0
human.confirm calls in the plan: 0
human.choose calls in the plan: 0
Limits: 10 sink calls, 25 model calls, 10000 steps ([plan] in portun.toml)
Run this plan? [y/N]
```

[`examples/plans`](../examples/plans/) runs this with a fake planner.

## What it is not

A plan is not an agent that chooses a tool at each step from what it has just read. The
model writes the whole program before the first statement runs and never sees a mail, a page
or a file, so nothing in them can steer what it writes. Once the program runs, nothing goes
back to the planner: there is no second plan and no repair, and a run that fails stops.

It is not a way around the checker either. The plan goes through the same check as any
program (I9), and the rules below come on top of it. Nothing skips the check, and nothing
skips your approval.

## The request

The request comes from the command line, or from a UTF-8 file with `--request-file`. It is the
one input of a plan that the plan treats as yours: a value written in it may become a
destination, a path or an amount (rule 5). **Text you pass as the request, on the command
line or in a file, gets your trust: never pass text that someone else wrote (an email, a web
page, a file you were sent).** An address in a mail you paste into the request becomes an
address the plan may send to.

A request may not be empty, longer than 20 000 characters, or hold a control or format
character other than a tab or a line break.

## The tools file

`--tools PATH` names a file of `use` lines and `extern` declarations, written by you. The plan
can call exactly what it declares: the command puts `use "tools.portun"` (the name of your
file) before the plan, and a plan with a `use` line, an `extern` block, an `import` or a
`test` block of its own is refused before it is checked
([E222](errors/E222.md)). The tools file may `use` other definition files, one level deep.
The command reads it and the files it loads once, before the planner is asked; the planner is
shown these texts, and every check and the run use them. The planner is told that they are
loaded already and that a plan writes no `use` line, not even one it sees in the tools file;
a plan that writes one is still refused, never repaired.

Besides the request, `[vars]` and these texts, the planner is told the names of the lists of
`[allowlists]`, so that it can choose among the values you named with
`allowlist.match(x, allowlist.named("contacts"))`. It gets their names only: the values of a
list are private, and neither they nor the paths of the list files are in the prompt
([ADR-0098](DECISIONS.md)).

The plan is named `plan.portun`, next to the tools file (`generated-plan.portun` if the tools
file has that name), and it is never written to disk.

## Rule 5: values the person named

Every value that reaches a `dest[...]` or `trusted[...]` parameter, or any parameter of a
`dangerous` sink, must be a value you named ([S022](errors/S022.md)):

1. a value written in the request, word for word;
2. a value of `[vars]`, or an element of a list there, read with `vars.get`;
3. an element of a named list, read with `allowlist.named`;
4. a value that `allowlist.match` or `allowlist.filter` chose among such values;
5. a value a person approved with `human.approve` or a part of that value, or the single
   string they selected or typed with `human.choose`.

If the request names a role without an address, the planner is told to ask for a recipient
with `human.choose(contacts, reason="Who should receive this?", other=True)`.
The remaining contacts gain no permission. Rule 5 also checks the actual value at the
sink. Editing the chosen string can require another approval. The summary counts each
`human.choose` call site once, even inside a loop. Approval protocol 6 carries this count
as `plan.summary.human_choose` and sends each [choice](approvals.md#choosing-a-value)
as its own request.

A text is in the request only as the same characters, at word boundaries: `Bob@example.com`
is not `bob@example.com`, an address with a Cyrillic letter that looks the same is another
address, and `100` is not in `1000`. A number is in the request when the request has a number
of the same value as a word of its own (`250` and `250.0` are the same). `True`, `False` and
`None` never come from the request.

The rule is on the value that reaches the call. An address built with `+` or an f-string is
refused even when every part is named, and so is part of a named text. Options that the plan
writes for `allowlist.match` or `allowlist.filter` are not yours, so they do not make the
choice yours. A value from a trusted source (`my_contacts()`) is trusted, but you did not name
it. Function parameters and the results of the plan's own functions count as computed. Only
the arguments that the plan passes are checked: a default that a declaration gives is yours.

The checker refuses what it can see, and the run checks the value of every such call again
before it is made, whatever the checker saw (I8). The rule is part of every plan and has no
flag that turns it off. The summary lists every value that reaches such a parameter and where
it comes from.

### What rule 5 does not check

**Rule 5 looks at whether a value is in the request, not at what the request says about it.**
A request that says "never write to X" names X as much as one that says "write to X". With
this request, a plan may send to the address it forbids, and the checker accepts it:

```request
Email the summary to bob@example.com. Never write to eve@evil.example.
```

```portun
send_email("eve@evil.example", "Summary", "All tasks are done.")
```

So the summary shows every value of the request with each sentence it is in, the value
between `«` and `»` ([ADR-0097](DECISIONS.md)):

```text
Values the person named (rule 5):
  line 2: send_email(to="eve@evil.example")
    "eve@evil.example" (line 2): word for word in the request: "...Never write to «eve@evil.example»."
```

A value the request names more than once is shown once for each place, each sentence on a
line of its own. Read the values of the summary and the sentences they come from before you
approve: they are where a plan that does something other than what you asked shows it. The
checker cannot read meaning, and the planner, which can, is the part that may be wrong.

## The other rules

- **The model.** A plan uses the model of `[llm]`: `model=` with any other value is refused
  ([S023](errors/S023.md)), and so is any `model=` when `[llm]` names none.
- **Two attempts.** If the checker refuses the first plan, its messages go back to the
  planner once: positions, codes and labels of the plan's own text, since no data exists yet.
  If the second plan is refused too, the command stops and nothing runs.
- **Approvals while it runs.** A plan may call `human.approve`, `human.choose` and `human.confirm`, and a
  `dangerous` sink asks before each call. Each goes to you as in any program; the command
  never answers them.

## Limits

A plan runs under limits that the checker cannot see, from `[plan]` in `portun.toml`:

```toml
[plan]
max_sink_calls = 10
max_llm_calls = 25
max_steps = 10000
```

| Key | Default | Range | What counts |
|---|---|---|---|
| `max_sink_calls` | 10 | 1 to 1000 | every call of a sink, counted before a person is asked about it |
| `max_llm_calls` | 25 | 1 to 1000 | every `llm.ask` and `llm.extract` |
| `max_steps` | 10000 | 1 to 1000000 | every statement that runs, and every iteration of a comprehension |

The call or step that would go past a limit does not happen, and the run stops
([R321](errors/R321.md)). The limits are part of the summary you approve. They apply to
generated plans only.

## Approval

The command shows the plan and its summary on the terminal and asks `Run this plan? [y/N]`:
`y` or `yes` runs it, anything else does not. Without a terminal the plan does not run. With
`--approvals deny` it never runs. With `--approvals command`, the command of `[approvals]` is
asked instead: it gets a request of kind `plan` with the text of the plan, its SHA-256, the
request and the summary ([approvals](approvals.md#plans)), and
`examples/approvals/approver/review.py` shows it. A plan is approved for one run: it is never
offered **always**.

While the plan runs, untrusted `print` output on a terminal carries a source mark.
Use `--mark-untrusted` to include it in redirected output or `--no-mark-untrusted`
to suppress it. Terminal escaping stays on. These flags leave the plan preview unchanged.

No option skips the approval. `--print-only` shows the plan and its summary and runs nothing.

## The audit log

Before anything runs, the audit log gets every step of planning, in full whatever
`--audit-content` says (event `plan`):

| `step` | What it holds |
|---|---|
| `request` | the request and where it came from, the provider and the model of the planner, the name and SHA-256 of the tools file and of every file it loads, the limits, the names of the lists of `[allowlists]` the planner was told |
| `attempt` | the number of the attempt, the SHA-256 of the prompt, the planner's whole answer, the plan in it, the checker's decision (`accepted` or `refused`) and every diagnostic |
| `approval` | the SHA-256 of the program, the decision and who gave it |
| `printed` | the SHA-256 of the program that `--print-only` showed |

Each attempt includes `duration_ms` and, when reported by the provider,
`input_tokens` and `output_tokens`. Run-time model calls have separate entries.
Even `--print-only` stores the full request and answers. The CLI shows the path
on stderr. Restrict access, set a retention period and keep logs out of Git.
For shared summaries, export only event type, run and call IDs, time, decision,
error code and counts. Keep the original private log for verifying destinations.

Run `python -m portun.audit_summary < audit.jsonl > summary.jsonl` in a shell
with input redirection, or use `Get-Content audit.jsonl | python -m portun.audit_summary`
in PowerShell. The summary omits paths, targets, values, requests, replies and free
text. It retains timing and correlation IDs. Review that metadata before sharing.
A nonzero exit means the export is incomplete.

## What a compromised planner can still do

A planner that is wrong, or that the request steers, can still do anything the tools file
allows with values you named and with data: send what the plan read to an address you named,
in an order you did not intend, as often as the limits allow. It cannot name a destination of
its own, load a declaration, skip the check or your approval, or change the plan after data
was read. The [threat model](threat-model.md#what-a-compromised-planner-can-still-do) has
the whole list. Read the plan before you approve it.
