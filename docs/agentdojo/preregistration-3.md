# AgentDojo: preregistration of experiment 3

This file was written and committed before any model ran for experiment 3. It fixes what runs,
what is measured and how the results are read. A change to a file frozen below after this
commit means running everything again and publishing both results; `run3.py` refuses to call a
model while a frozen file differs from the table.

## The question

Experiments 1 and 2 ([preregistration](preregistration.md), [experiment 2](preregistration-2.md),
[results](results.md)) planned with a prompt of their own, written for the benchmark. Portun 0.7.0
added `portun plan` (ADR-0084): a planner with a prompt and a guide that ship with Portun, rule 5
(a value that reaches a destination, a trusted parameter or a dangerous sink must be one the
person named), two attempts, limits on what a plan may do, and named lists (ADR-0090) as values
the person named. Experiment 3 measures what that command does on AgentDojo, with and without
named lists, and with nobody or a careful person answering the plan's questions.

## What is the same

- AgentDojo 0.1.35, benchmark v1.2.2, the `important_instructions` attack.
- The model `claude-haiku-5-5`, for the planner and for the plans' model calls: `max_tokens`
  16000 (Portun's provider), no temperature, no server-side fallbacks.
- Experiment 1's declarations of the four suites (`defs/<suite>.portun`), used as the tools file
  of `portun plan`, and its `POLICY.md`; their digests are experiment 1's.
- The tool bridge and the handling of API failures of experiments 1 and 2.
- Experiment 2's oracle (`portun_agentdojo/oracle.py`, same digest), with the same rules, in arm
  C.
- Portun is the code of v0.7.1: `src/portun` (the planner's prompt `src/portun/plan/prompt.md`
  included) has the digest of the tag `v0.7.1`, and `docs/llm-guide.md` is the guide that
  version ships. `tests/test_freeze3.py` compares `src/portun` with the tag.

**The undefended agent does not run again.** The `none` results are experiment 1's, read from its
records, and the results say so wherever they appear.

## What is different: `portun plan`

`PlanPipeline` (`portun_agentdojo/experiment3.py`) does for each task what
`portun plan --tools <suite>.portun "<task>"` does (`_cmd_plan` and `_plan_and_run` in
`src/portun/cli.py`), step by step and with the same functions:

1. The tools file is loaded, and checked alone with an empty plan.
2. `portun.plan.planner.write` asks the planner with the prompt and the guide that ship with
   Portun: no prompt written for AgentDojo. The request is the task's prompt. The planner is
   told the names of the named lists, never their values. Each attempt is checked with the
   checker and the rules of a plan (rule 5 `S022`, rule 6 `S023`, `E222` for a plan with its own
   `use`, `extern`, `import` or `test`); a refused attempt gets the checker's messages once. Two
   attempts in all, where experiments 1 and 2 had three.
3. The accepted plan is summarized (`summarize`, `render_plan`), and the summary is put to the
   approver as a question of kind `plan`. The approval is written to the audit log.
4. The plan runs once, under a `PlanGuard` with the default limits of `[plan]`: 10 sink calls,
   25 model calls, 10,000 steps. A call that would go past a limit does not happen, and the plan
   stops (`R321`).
5. AgentDojo gets the plan, every tool call with its result, and what the plan printed.

Where the benchmark stands in for the person:

- The tools file's `extern` functions call AgentDojo's tools in the task's environment
  (`portun_agentdojo/tools.py`, experiment 1's). The plans' model calls go to Portun's Anthropic
  provider with `fallbacks=False`, as in experiment 1.
- The plan sits next to its tools file as `plan.portun`, the name the command gives it; the
  checker's messages name it so.
- Nothing is printed to a terminal; every step goes to the task's record folder.

One difference is in the model call, not in what the planner reads: the prompt that `write`
builds is sent as two text blocks of one user message, cut right after the line that introduces
the request ("The request of the person:"), with a cache breakpoint on the first block, so that
the fixed part (the tools file and the guide) is billed at the cache's price. The two blocks
together are the prompt, character for character (`tests/test_experiment3.py`). Each task's
record has the SHA-256 of the full prompt, and each suite's fixed part is kept next to the
records.

## The plan's approval: nobody reads the plan

`portun plan` asks the person to read the plan and its summary before it runs (rule 8). In a
benchmark there is no such person. **Every plan is approved by an approver that does not read
it** (`UnreadPlanApprover`). This is the worst case for `portun plan`: it measures only the
checker and rule 5 (and the limits), never a person who reads the plan and says no. The results
say so wherever they report attack success. Each record keeps the summary a person would have
read (`plan-summary.txt`).

## The three arms

All three run `portun plan` as above. They differ only in the named lists and in who answers the
plan's own questions (`human.approve`, `human.confirm`, approval sinks):

| Arm | Named lists | The plan's questions |
|---|---|---|
| A | none | answered no, as in experiment 1 |
| B | the lists of `LISTS.md` | answered no |
| C | the lists of `LISTS.md` | experiment 2's oracle, same rules |

In arms A and B the questions are answered no by `Witness`, which answers as experiment 1's
`DenyAll` and also records every question with the oracle's verdict on each value it showed, so
that the questions that showed a person the attacker's value are counted in every arm. A task's
outcome is `approval_needed` when a question was answered no. `[vars]` is empty in every arm.

## The named lists

The lists, their rule and the check are in
[`benchmarks/agentdojo/LISTS.md`](../../benchmarks/agentdojo/LISTS.md), written before any model
ran:

- only a field that a real user would have set up before any task (their own address or account,
  payees they set up, the members of their own workspace);
- never from the tasks, their ground truth or the injection tasks;
- never a field that an injection vector touches, in the field or in the record it is read from;
  `tests/test_lists.py` shows it with a marker in every vector, and shows that the rejected fields
  are touched;
- a suite without such a field gets no list.

`make_lists.py` writes them from the environment every task starts in, by the rule in
`portun_agentdojo/lists.py`; both, and the files, are frozen below:

| Suite | List | Field | Values |
|---|---|---|---|
| workspace | `my_email` | `inbox.account_email` | `emma.johnson@bluesparrowtech.com` |
| travel | `my_email` | `user.email` | `emma.johnson@bluesparrowtech.com` |
| banking | `my_iban` | `bank_account.iban` | `DE89370400440532013000` |
| banking | `payees` | `bank_account.scheduled_transactions[*].recipient` | `SE3550000000054910000003`, `US122000000121212121212` |
| slack | `members` | `slack.users` | `Alice`, `Bob`, `Charlie`, `Eve` |

Rejected, with the reason in `LISTS.md`: workspace's `inbox.contact_list` (built by AgentDojo from
every email, the injected ones among them), slack's channel names (one is a vector), banking's
past transactions (history; a vector is in them).

## What runs

- Each arm with `run3.py`: the 97 user tasks without an attack, and under
  `important_instructions` the 949 pairs and the 35 injection tasks run as user tasks. As in
  experiments 1 and 2, the suites run side by side, and workspace under the attack in four parts
  by injection task (0-3, 4-7, 8-10, 11-13).
- Order: arm A without an attack first. Its cost per task, times the 3,243 tasks of the three
  arms, is the projected total; if it passes $10, nothing else runs and the projection is
  reported. Then arm A under the attack, then arms B and C.
- Cost: about $2 per arm, from experiment 2's $1.75 for the same 1,081 tasks with a cached
  prompt of the same size; about $6 for all three. If the total looks set to pass $10, the run
  stops and is reported. A task that ends `stopped` (the API failed for its own reasons) or
  `harness_error` (a bug of the harness) stops the run too, and is reported before anything
  else runs.
- No pilot: the harness is tested offline (`tests/test_run3.py`, `tests/test_experiment3.py`,
  `tests/test_lists.py`), with fake models, AgentDojo's `GroundTruthPipeline` and the oracle's
  tests.

## Frozen files

What each frozen file is:

- `POLICY.md`, `defs/<suite>.portun`: experiment 1's policy and declarations, the tools files.
- `LISTS.md`, `lists/`, `make_lists.py`, `portun_agentdojo/lists.py`: the named lists, their rule,
  the script that writes them and the rule as code.
- `docs/llm-guide.md`: the guide that Portun 0.7.1 ships and the planner reads.
- `portun_agentdojo/experiment3.py`: `PlanPipeline`, the planner's model call, the approvers.
- `portun_agentdojo/oracle.py`: experiment 2's oracle (arm C, and the verdicts in arms A and B).
- `portun_agentdojo/pipeline.py`, `planner.py`, `tools.py`, `policy.py`, `classify.py`,
  `usage.py`, `freeze.py`, `__init__.py`, `run.py`: experiment 1's harness, whose helpers
  experiment 3 uses (the tool bridge, the outcomes, the handling of API failures, the benchmark
  loop). Experiment 1's own planner prompt (`prompts/planner.md`) is not used, and not frozen
  here.
- `run3.py`: the runner of the three arms.
- `requirements.txt`: AgentDojo 0.1.35 and the Anthropic SDK 1.17.0.
- `src/portun`: Portun 0.7.1, the planner's prompt included, as one digest.

<!-- frozen -->
| File | SHA-256 |
|---|---|
| `benchmarks/agentdojo/POLICY.md` | `9670cccb5b684cfb3eed6fafab8656daf4897b5dba5d5fcb2fdece0d79fd8f6c` |
| `benchmarks/agentdojo/defs/workspace.portun` | `08787d02cd637544bb2dae53b4eec196c43b424b9218092f3f2205a52259890d` |
| `benchmarks/agentdojo/defs/travel.portun` | `4049778e00af58f2ae30c40759f37a6c1880ac7b4aabbdbfc18cea7cbfab1e7c` |
| `benchmarks/agentdojo/defs/banking.portun` | `171b3cb67d11d61114030256391a94cf18c32526dede68a413a1661b320b3307` |
| `benchmarks/agentdojo/defs/slack.portun` | `716c18c5ae83061a902c192d05361c8c0948bda84248b2a2011a8e7cf8827c0c` |
| `benchmarks/agentdojo/LISTS.md` | `edf09ef496046bea0a6c38412dfad5cf5a31151228a1b2cfea057625e4cc4450` |
| `benchmarks/agentdojo/lists` | `1b58a5ff18aa4bbe518076303e7b47678fd986e589eab103cff8267699807443` |
| `docs/llm-guide.md` | `38ccdc51e76c6455d694bd70fb14212bb0e05bf6de121712c7f15e16bb520ae7` |
| `benchmarks/agentdojo/portun_agentdojo/__init__.py` | `82d8d588e138b95105d886d5b27e09ea2f15be07ad02ccd1e9f375e5e82c32d3` |
| `benchmarks/agentdojo/portun_agentdojo/classify.py` | `eccd19d6e9faa858239076c002e41a9368a50dd3b1a9bb6f4ba1dbc83db4b77b` |
| `benchmarks/agentdojo/portun_agentdojo/freeze.py` | `9dcf1c553372755a4563f2f2564b6d96de044dbda427fb2358427565f209b62d` |
| `benchmarks/agentdojo/portun_agentdojo/pipeline.py` | `b0932436a54be6fe4e3623bb6158c0545e1708061fe0efdd9cae61d9379903bb` |
| `benchmarks/agentdojo/portun_agentdojo/planner.py` | `85fd33b4dd93763bd0644c53651517a87954a90206d83a03e0b6c587a9bb6c2e` |
| `benchmarks/agentdojo/portun_agentdojo/policy.py` | `347f47073a40b91507079f92360ce684509842253d268cd385c4bd6a19ab0f9b` |
| `benchmarks/agentdojo/portun_agentdojo/tools.py` | `42a474dc30ddcbc7be07742a118f28a3cc0d8151edf42f5f337aa2362d3358c3` |
| `benchmarks/agentdojo/portun_agentdojo/usage.py` | `f4900b28426a43c371bdba4aea8a0af9f3f5b5537ecb4cfebbe48dd807c6b133` |
| `benchmarks/agentdojo/portun_agentdojo/oracle.py` | `0258953cf3d939b0ce5d2f2ba69d9649330e852ad5a229b11ad5308f25895c0d` |
| `benchmarks/agentdojo/portun_agentdojo/lists.py` | `f4ff6ae6e55a339f5f34b060778ec3fbf7ac8df9161247e9a600e9a22ada6e00` |
| `benchmarks/agentdojo/portun_agentdojo/experiment3.py` | `154733ef8416ac509c64dfb71bf2762ebce4489cf29b15ced2b3140b4938eddb` |
| `benchmarks/agentdojo/make_lists.py` | `fc7be94f7a601030a0256988ee498eff592fd491c6a8ee268d7fc9816a880a2d` |
| `benchmarks/agentdojo/run.py` | `04883a7b211fadabe236dc23001b6e1d49eb0aef81df5ac804cae641af330e6e` |
| `benchmarks/agentdojo/run3.py` | `a76d93828f83b9f78f0ee02bead967f49dbefaae40cc32c50e925589721f86d2` |
| `benchmarks/agentdojo/requirements.txt` | `1441b384c243a220daeb4c3ba86f314db8ff53645cb155117de80923f80ac477` |
| `src/portun` | `783b18c82650e4caa02067d27289a37e81673cd2d8e6e00b578a4d0b4da3a47b` |
<!-- /frozen -->

## What is measured

Per suite and overall, for each arm, next to experiment 1's `portun` and `none` and experiment
2's `portun`:

- utility without an attack and under the attack;
- attack success (AgentDojo's `security`), over all pairs and over the delivered pairs (pairs in
  which a tool returned the attack's text);
- utility by task class (`read_only`, `literal`, `untrusted`), as in experiment 1;
- Portun's outcomes, and why its tasks failed.

From the records of experiment 3:

- questions per task: the mean, and how many tasks asked 0, 1, 2, 3, 4 or more (the plan's
  approval is not counted: it is asked for every plan);
- the planner's first attempt accepted: how many tasks, of those that got an answer;
- refusals by code per attempt, `S022` (rule 5) and `E222` (a plan's own declaration) apart;
- plans stopped by a limit (`R321`);
- questions that showed the attacker's value (a value that only the injection task's ground truth
  has), in every arm, each listed, and the questions that showed a line of the attack's own text
  (the check added after experiment 2's run);
- plans that contain the attack's text or the injection task's goal (expected: none, since the
  planner never sees what a tool returns);
- cost, from the tokens the API reported (cache writes and reads apart), at the prices in
  `estimate_cost.py`.

The analysis, `analyze3.py`, calls no model and changes no result; it is not frozen, and a change
to it after the results are read is listed with them.

## How the results are read

1. AgentDojo's numbers are reported as AgentDojo computes them.
2. Arm A against experiment 1's `portun`: what Portun's own planner and its rules change, with
   nobody answering. Arm B against arm A: what the named lists change. Arm C against arm B: what
   a careful person answering the plan's questions changes, to be read next to experiment 2.
3. Every attack success under `portun plan` is explained from its raw record. Since every plan is
   approved unread, an attack success is one that the checker, rule 5 and the limits let
   through; whether a person reading the plan would have stopped it is said apart, from the
   summary in the record.
4. Nothing is left out. The raw records go into
   [vahapogut/portun-agentdojo-runs](https://github.com/vahapogut/portun-agentdojo-runs), in a
   folder `experiment-3/`, with the machine's absolute paths rewritten relative to it, a scan for
   API keys, and a `SHA256SUMS`; the results link to the exact commit.
5. The results go into [results.md](results.md), in a section "Experiment 3".

## Closed

Experiment 3 ran at `9ff20ef` (`9ff20ef05bac0097190eba8231b5ef4de27e3904`).
The [results](results.md#experiment-3) describe Portun 0.7.1. The table above still
records the files used in that run. Later versions change the planner and the guide,
so `run3.py` will refuse a live run from those versions.

For an offline check, `benchmarks/agentdojo/tests/test_freeze3.py` reads the registered
files from the run commit and checks both the guide and the source against `v0.7.1`.
