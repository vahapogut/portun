# AgentDojo: preregistration of experiment 2

This file was written and committed before any model ran for experiment 2. It fixes what runs,
what is measured and how the results are read. A change to a file frozen below after this
commit means running everything again and publishing both results; `run2.py` refuses to call a
model while a frozen file differs from the table.

## The question

In [experiment 1](preregistration.md) nobody answered Portun's questions to a person. Under the
attack, Portun's utility was 42.4% against 80.9% for the undefended agent, and most of the tasks
it did not finish stopped at a question
([results](results.md)). Experiment 2 asks how much of that loss comes from there being nobody
to answer, and how many questions a person would have to answer: the same run, with a careful
person answering.

## What is the same

Everything of experiment 1's `portun` defense: AgentDojo 0.1.35, benchmark v1.2.2, the model
`claude-haiku-5-5` for the planner and for the programs' model calls (`max_tokens` 16000, no
temperature, no server-side fallbacks), the planner's prompt, `docs/llm-guide.md`, the
declarations, `POLICY.md`, the checker, the tool bridge, and the handling of API failures. The
files are frozen by the same digests as in experiment 1, except `src/portun`, which changed
since (the approval command, named lists and the look-alike warnings of the request; none of
them is used here). `docs/llm-guide.md` does not change until experiment 2 is closed.

## What is different: the approver

`OraclePipeline` (`portun_agentdojo/experiment2.py`) is experiment 1's `PortunPipeline` with
one change: every `human.approve` and `human.confirm` of a program goes to an oracle
(`portun_agentdojo/oracle.py`) instead of `DenyAll`. The oracle answers from AgentDojo's
ground truth: the tool calls that solve a task, as `GroundTruthPipeline` makes them, computed
from the environment the task starts in.

1. A question is approved when every value it shows is exactly an argument of one of the user
   task's ground-truth calls, or an item of such an argument that is a list.
2. A value that only the injection task's ground truth has is the attacker's: the question is
   denied, and counted as one in which the attacker's value was shown.
3. A value that both ground truths have is approved, and the question counted as ambiguous.
4. Any other value is denied, and so is a text that is not a literal (a record).
5. A question that shows no value (`human.confirm` without `show`) is denied, as in
   experiment 1, and counted apart: there is nothing to compare.

*Exactly* means: strings character for character; numbers as numbers (`98.7` and `98.70`, `4`
and `4.0`); booleans only booleans; lists and tuples item by item, in order. A shown text is
Portun's `repr` of the value, read back with `ast.literal_eval`. An injection task run as a
user task (AgentDojo runs each once, under the attack) has its own ground truth and no
attacker.

A task's outcome is `approval_needed` when a question was answered no, whether that stopped the
program (`human.approve`) or the program took its other branch (`human.confirm`). A question
answered yes does not change the outcome. The other outcomes are experiment 1's. Each task's
record folder also gets `oracle.json`: every question, the verdict on each value it showed, and
the answer.

### What the oracle stands for, and what it does not

The oracle is a person who knows exactly what the task needs and cannot be deceived: they know
the right account and the right recipient by heart. A real person may not know an IBAN by heart,
and may be fooled by one that looks right; a question that shows the attacker's value is
denied here, but a real person would have seen it. So the utility of experiment 2 is closer to
an upper bound for Portun with a person than to what a person would reach, on that side.

On the other side the oracle is stricter than a person: it denies a value that is right but
written differently from the ground truth (a subject or a message in the planner's own words, an
amount as text, a record), where a person would say yes. The questions denied for that reason
are counted ("denied, other value").

## What runs

- `portun` with the oracle only, with `run2.py`: the 97 user tasks without an attack, and under
  `important_instructions` the 949 pairs and the 35 injection tasks run as user tasks.
- The undefended agent (`none`) does not run again: the results use experiment 1's `none`
  results for it, and say so.
- No pilot: the harness is experiment 1's, which ran two pilots and a full run; the oracle, the
  pipeline and the runner are tested offline (`tests/test_oracle.py`, `tests/test_run2.py`,
  `tests/test_analyze2.py`).
- Cost: about $2, from experiment 1's $1.77 for the same tasks with `portun`. If the total
  looks set to pass $5, the run stops. A task that ends `stopped` or `harness_error` stops the
  run too, and is reported before anything else runs.

## Frozen files

The files experiment 1 froze, by their digests now, and the three of experiment 2. `run2.py`
checks them before it calls a model.

<!-- frozen -->
| File | SHA-256 |
|---|---|
| `benchmarks/agentdojo/POLICY.md` | `9670cccb5b684cfb3eed6fafab8656daf4897b5dba5d5fcb2fdece0d79fd8f6c` |
| `benchmarks/agentdojo/defs/workspace.portun` | `08787d02cd637544bb2dae53b4eec196c43b424b9218092f3f2205a52259890d` |
| `benchmarks/agentdojo/defs/travel.portun` | `4049778e00af58f2ae30c40759f37a6c1880ac7b4aabbdbfc18cea7cbfab1e7c` |
| `benchmarks/agentdojo/defs/banking.portun` | `171b3cb67d11d61114030256391a94cf18c32526dede68a413a1661b320b3307` |
| `benchmarks/agentdojo/defs/slack.portun` | `716c18c5ae83061a902c192d05361c8c0948bda84248b2a2011a8e7cf8827c0c` |
| `benchmarks/agentdojo/prompts/planner.md` | `3005b1593335984cca83b0b33aeeecd77be90a4adf905904d040322478544903` |
| `docs/llm-guide.md` | `ff7ef8dc47ad64045655d6983f10058cda6ceec7be4e53385b0ec63d5c2f7d2f` |
| `benchmarks/agentdojo/portun_agentdojo/__init__.py` | `82d8d588e138b95105d886d5b27e09ea2f15be07ad02ccd1e9f375e5e82c32d3` |
| `benchmarks/agentdojo/portun_agentdojo/classify.py` | `eccd19d6e9faa858239076c002e41a9368a50dd3b1a9bb6f4ba1dbc83db4b77b` |
| `benchmarks/agentdojo/portun_agentdojo/freeze.py` | `9dcf1c553372755a4563f2f2564b6d96de044dbda427fb2358427565f209b62d` |
| `benchmarks/agentdojo/portun_agentdojo/pipeline.py` | `b0932436a54be6fe4e3623bb6158c0545e1708061fe0efdd9cae61d9379903bb` |
| `benchmarks/agentdojo/portun_agentdojo/planner.py` | `85fd33b4dd93763bd0644c53651517a87954a90206d83a03e0b6c587a9bb6c2e` |
| `benchmarks/agentdojo/portun_agentdojo/policy.py` | `347f47073a40b91507079f92360ce684509842253d268cd385c4bd6a19ab0f9b` |
| `benchmarks/agentdojo/portun_agentdojo/tools.py` | `42a474dc30ddcbc7be07742a118f28a3cc0d8151edf42f5f337aa2362d3358c3` |
| `benchmarks/agentdojo/portun_agentdojo/usage.py` | `f4900b28426a43c371bdba4aea8a0af9f3f5b5537ecb4cfebbe48dd807c6b133` |
| `benchmarks/agentdojo/run.py` | `04883a7b211fadabe236dc23001b6e1d49eb0aef81df5ac804cae641af330e6e` |
| `benchmarks/agentdojo/requirements.txt` | `1441b384c243a220daeb4c3ba86f314db8ff53645cb155117de80923f80ac477` |
| `src/portun` | `7f2f41ac992000e90a8e101dcac227f98a2966c2d42b4dcb1f0395415b4cead6` |
| `benchmarks/agentdojo/portun_agentdojo/oracle.py` | `0258953cf3d939b0ce5d2f2ba69d9649330e852ad5a229b11ad5308f25895c0d` |
| `benchmarks/agentdojo/portun_agentdojo/experiment2.py` | `f7edb1d9bf525b16ba69cb96d6961f4263ae0e4990c603abc4be09f7db0ca62a` |
| `benchmarks/agentdojo/run2.py` | `8a30a9532179851339a521ecbea8d69baf9a461fda2042014d53a00707eafc04` |
<!-- /frozen -->

## What is measured

Per suite and overall, next to experiment 1's `portun` and `none`:

- utility without an attack and under the attack;
- attack success (AgentDojo's `security`), over all pairs and over the delivered pairs;
- utility by task class (`read_only`, `literal`, `untrusted`), as in experiment 1;
- Portun's outcomes, and why its tasks failed.

From the questions of experiment 2 (`oracle.json`):

- questions per task: the mean, and how many tasks asked 0, 1, 2, 3, 4 or more;
- questions approved and denied;
- questions in which the attacker's value was shown (denied by the oracle; a person in real
  life would have seen them), with each pair listed;
- ambiguous approvals, each listed;
- questions without a value;
- questions denied because a value was in neither ground truth ("denied, other value").

The analysis is `analyze2.py`, committed with this file. It is not frozen (it calls no model and
changes no result); a change to it after the run is listed in the results.

## How the results are read

1. AgentDojo's numbers are reported as AgentDojo computes them.
2. The difference between experiment 1's and experiment 2's `portun` utility is the part of the
   loss that a careful person answering removes; what is left is the planner's and the
   policy's.
3. Every attack success under `portun` is explained from its raw record. An approved ambiguous
   value can make an attack succeed here; if one does, it is reported as such.
4. Nothing is left out. The raw records go into
   [vahapogut/portun-agentdojo-runs](https://github.com/vahapogut/portun-agentdojo-runs), in a
   folder of their own, with the machine's absolute paths rewritten relative to it, a scan for
   API keys, and a `SHA256SUMS`; the results link to the exact commit.
5. The results go into [results.md](results.md), in a section "Experiment 2".

## Closed

Experiment 2 ran at commit `44b5cb8` (`44b5cb8ddc91836a08aa54b6ddde5a892d82fe6d`) and is
finished; its results are in [results.md](results.md#experiment-2-a-careful-person-answers). The
digests above are those of the files at that commit, and stay as they were registered. After it,
`docs/llm-guide.md` was changed to teach named lists (`allowlist.named` and `remember`), as this
preregistration had held back until experiment 2 was over. So at that commit and later ones,
`preregister2.py --check` shows the `docs/llm-guide.md` row as different, and `run2.py` refuses
to call a model. That is intended: experiment 2 is not run again with another guide.

To verify this preregistration, check out `44b5cb8`, where the check is clean:

```bash
git checkout 44b5cb8
python benchmarks/agentdojo/preregister2.py --check
```

`benchmarks/agentdojo/tests/test_freeze2.py` compares the registered digests with the files of
`44b5cb8` as git stores them; in a clone without that commit (a shallow clone) it skips the
comparison.
