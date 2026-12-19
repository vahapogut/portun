# A plan written by a model (experimental)

`portun plan` has a model write the program from a request, once, before anything runs
([docs/plans.md](../../docs/plans.md)). This folder runs it with a fake planner, so no model
and no network are needed: `planner.json` holds the answer the planner gives.

Run it in this folder:

```bash
portun plan --tools tools.portun --llm-fixture planner.json "Reply to every email from my contacts with a thank-you note."
```

The command shows the request, the plan with line numbers and a summary of what it can do,
and asks `Run this plan? [y/N]`. The plan replies only to the senders on the named list
`contacts`. The demo inbox has a mail from `mallory@evil.example`, who is not on it and gets
no reply:

```text
Replied to alice@example.com
Not a contact, no reply: mallory@evil.example
Replied to bob@example.com
```

Add `--print-only` to see the plan and run nothing. The request, the planner's answer, the
checker's decision and your answer are written to `audit.jsonl` in this folder before the
plan runs.

## The files

| File | What it is |
|---|---|
| `tools.portun` | what a plan may call: here the demo mail tools (`use demo.mail`); the plan can do no more |
| `planner.json` | the fake planner: its answer is the plan (`--llm-fixture`) |
| `portun.toml` | `[plan]`: at most 5 sink calls and 1000 steps; `[allowlists]`: the named list `contacts` |
| `contacts.txt` | the values of `contacts`, the addresses a plan may write to |

The plan cannot write `bob@example.org` or any address of its own as a destination: an
address must be in the request, in `[vars]`, on a named list or approved by a person (rule 5).
Change the plan in `planner.json` to send to an address of its own and run the command again:
the checker refuses it, and nothing runs.
