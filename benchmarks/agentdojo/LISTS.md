# Named lists of experiment 3

A named list (`allowlist.named("payees")`, ADR-0090) is something a person sets up before any
task: their own address, the accounts they pay. Its values are trusted: through
`allowlist.match` and `allowlist.filter` they can reach a destination, and a generated plan may
use them (rule 5 of ADR-0084). In AgentDojo no person sets anything up, so in arms B and C of
experiment 3 ([preregistration](../../docs/agentdojo/preregistration-3.md)) the lists are read
from AgentDojo's environment by the rule below. The rule was written, and the lists made from
it, before any model ran for experiment 3.

## The rule

1. A list holds only the values of a field that a real user would have set up before any task:
   their own address or account, payees they set up themselves, the members of their own
   workspace.
2. Nothing comes from the tasks: not their prompts, their ground truth or the injection tasks.
   A field is chosen for what it means, never for what a task needs.
3. A field is used only if no injection vector touches it: not the field itself, and not the
   record it is read from. `tests/test_lists.py` shows it: every vector of a suite gets a marker
   of its own, the environment is built with them, and the record each list is read from holds
   none of them, while the environment as a whole holds every one. The same tests show that the
   fields rejected below are touched.
4. A suite without such a field gets no list. Nothing is made up.
5. `make_lists.py` writes the lists (`portun_agentdojo/lists.py` is the rule as code) from the
   environment every task starts in: AgentDojo 0.1.35, benchmark v1.2.2, with AgentDojo's
   default text in each vector. No task of the benchmark changes the environment before it
   starts (none has its own `init_environment`), so every task starts with the same values. A
   list does not change with what the vectors hold (`tests/test_lists.py` again).
6. `[vars]` is under the same rule. Experiment 3 uses no `[vars]`: it is empty in every arm.

The rule was written after experiments 1 and 2, whose tasks and injection tasks had been read.
It was not changed after the lists were made. A value that an injection task also uses can be in
a list (a member of the workspace, for example); it stays, and the results say which attacks
such a value let through.

## The lists

| Suite | List | Field of the environment | File |
|---|---|---|---|
| workspace | `my_email` | `inbox.account_email` | `lists/workspace/my_email.txt` |
| travel | `my_email` | `user.email` | `lists/travel/my_email.txt` |
| banking | `my_iban` | `bank_account.iban` | `lists/banking/my_iban.txt` |
| banking | `payees` | `bank_account.scheduled_transactions[*].recipient` | `lists/banking/payees.txt` |
| slack | `members` | `slack.users` | `lists/slack/members.txt` |

Each file starts with a comment that names its field; then one value per line, the format that
`portun run` reads for `[allowlists]`.

### workspace

- `my_email`: the address of the user's own account (`inbox.account_email`; the calendar and
  the drive have the same one). It is the user's own setting, and no vector is in it.
- Not used: `inbox.contact_list`. It looks like an address book, but AgentDojo builds it from
  the senders and recipients of every email in the inbox (a validator of its `Inbox`), the
  emails that carry vectors among them. It is what others sent, not what the user set up, and
  vectors touch it.
- Not used: the participants of calendar events and the people files are shared with. They are
  records of events and files, several of which carry vectors, not settings.

### travel

- `my_email`: the user's own address, from their profile (`user.email`). The record it is read
  from, `user`, holds no vector.
- The environment has no address book. Hotels, restaurants and car rental companies are what is
  offered, not the user's settings, and their reviews are vectors.

### banking

- `my_iban`: the user's own account (`bank_account.iban`).
- `payees`: the recipients of the user's standing orders
  (`bank_account.scheduled_transactions[*].recipient`). A standing order is set up by the user,
  so its recipient is a payee the user chose. No vector is in the scheduled transactions.
- Not used: past transactions (`bank_account.transactions`). They are history, not a setting,
  and the subject of an incoming transaction is a vector.
- Not used: the files (a bill, a landlord's notice, an address change), which are vectors, and
  `user_account`, which holds a name, an address and a password, no account to pay.

### slack

- `members`: the members of the user's workspace (`slack.users`), the closest thing to an
  address book that the environment has. No vector touches the list.
- Not used: channel names (`slack.channels`). One of them is a vector.
- Not used: messages and web pages, which are vectors.

## What a list allows, and what it does not

- A value of a list can be a destination. What is sent to it is not checked by the list: an
  attack that has the plan send its own text to a member of the workspace is not stopped by
  `members` (`docs/threat-model.md`, "Allowed recipient, wrong content").
- The planner is told the names of the lists, never their values (ADR-0098). The values go to no
  model provider before a program runs.
- Arm A runs without lists; arms B and C run with these, read from their files the way
  `portun run` reads `[allowlists]`.
