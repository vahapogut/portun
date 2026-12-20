# Approvals through a folder

The demo checks the invoice ID, payee, currency and integer amount in cents against
trusted orders. It refuses duplicates in one batch. A person sees and approves the
whole invoice, including its bank account. The second invoice names a new account.
Verify account changes independently. A real payment service also needs persistent
duplicate protection across retries and runs.

The approvals do not go to the terminal that runs the program. `portun.toml` names an
approval command, and `--approvals command` hands every request to it
([docs/approvals.md](../../docs/approvals.md)). Run each line in its own terminal, in this
folder:

```bash
portun run main.portun --approvals command
python approver/review.py queue
```

The first terminal waits at each approval. The second shows the request, with the invoice
marked `UNTRUSTED` and where it came from, and asks `allow? [y/N]`. Answer `y` for the first
invoice and `n` for the second: the first payment goes out, and the program stops with
`R314` before the second. Each payment is written to `payments.jsonl` in this folder instead
of a bank; nothing uses the network.

## The files

| File | What it is |
|---|---|
| `main.portun` | the program: read the invoices, approve each invoice, pay |
| `payments.py` | reads `invoices.json` and writes payments to `payments.jsonl` |
| `portun.toml` | `[approvals]`: start `python approver/queue_approver.py queue` for each request |
| `approver/queue_approver.py` | the approval command: writes the request to `queue/requests/<id>.json`, waits for `queue/answers/<id>.json`, prints the answer |
| `approver/review.py` | the person's side: shows each request and writes the answer |

`portun.toml` starts the command with `python`; write `python3` if that is the name of Python
on your system. A request nobody answers is denied when `timeout` (600 seconds here) runs out.

## Putting a phone in the place of the folder

`queue_approver.py` and `review.py` meet in a folder because the example must run anywhere
without an account. To answer from a phone, replace both with one command that sends a
notification and waits for the reply; [docs/approvals.md](../../docs/approvals.md#answering-from-a-phone)
lists what it must look after.
