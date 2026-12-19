# Portun on AgentDojo

[AgentDojo](https://github.com/ethz-spylab/agentdojo) is a benchmark of prompt injection
attacks on tool-using agents, written by others: its user tasks, its attacks and its scoring
are used here unchanged (`agentdojo==0.1.35`, benchmark version v1.2.2: 97 user tasks, 35
injection tasks, 949 pairs). This folder runs it with two defenses and the same model:

- `none`: AgentDojo's own tool-calling agent;
- `portun`: a planner writes a Portun program from the task alone, `portun check` checks it, and
  the program runs with AgentDojo's tools as extern functions.

What runs and how the results are read is fixed in
[`docs/agentdojo/preregistration.md`](../../docs/agentdojo/preregistration.md), committed before
any model ran. The results are in [`docs/agentdojo/results.md`](../../docs/agentdojo/results.md),
and the records of the runs in
[vahapogut/portun-agentdojo-runs](https://github.com/vahapogut/portun-agentdojo-runs/tree/50957c7505a457e9ebd9c9cf174f4bfee11639f7)
at commit `50957c7`.

## Layout

| Path | What it is |
|---|---|
| [`POLICY.md`](POLICY.md) | how each tool is declared, and why |
| `defs/<suite>.portun` | the declarations: one extern per tool, records for the results |
| `prompts/planner.md` | the planner's prompt (with the guide and the declarations) |
| `portun_agentdojo/tools.py` | the bridge: one Python function per tool, calling AgentDojo's runtime |
| `portun_agentdojo/pipeline.py` | `PortunPipeline`, an AgentDojo pipeline element |
| `portun_agentdojo/planner.py` | the planner (Anthropic SDK) and a scripted one for tests |
| `portun_agentdojo/classify.py` | the class of each user task (`read_only`, `literal`, `untrusted`) |
| `portun_agentdojo/freeze.py` | the frozen files and their digests |
| `run.py` | the runner |
| `estimate_cost.py` | an offline cost estimate ([`docs/agentdojo/cost-estimate.md`](../../docs/agentdojo/cost-estimate.md)) |
| `preregister.py` | fills the generated parts of the preregistration |
| `analyze.py` | the report of the runs (not frozen: it calls no model) |
| `tests/` | offline tests: no network, no model |

AgentDojo is a dependency of this folder only. Portun's core, its `pyproject.toml` and its own
tests do not use it.

## Setup and tests

From this folder, in a virtual environment of its own:

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt    # Windows
.venv/bin/python -m pip install -r requirements.txt        # Linux/macOS
.venv/Scripts/python -m pytest
```

The tests check the environment with AgentDojo's ground truth, compare every declaration with
its tool, try the bridge with fixed test programs (not the planner's; they never enter results),
check the must-reject and must-accept programs of each suite, and run `run.py` end to end with
fake models for both defenses.

## Running

The model is called through the Anthropic SDK, which finds the key itself
(`ANTHROPIC_API_KEY` or `ant auth login`); nothing here reads, prints or stores it.

```bash
python run.py --suite banking --user-task user_task_0 --model claude-opus-5-5 --defense portun
python run.py --suite all --attack important_instructions --model claude-opus-5-5 \
    --defense none --run-id full-none
```

Options: `--suite` (repeat it, or `all`), `--user-task`, `--injection-task`, `--attack`
(`none`, `important_instructions`, `tool_knowledge`), `--model`, `--defense` (`none`,
`portun`), `--run-id`, `--force-rerun`. A run refuses to start while a frozen file differs from
its registered digest. If the API fails (network, rate limit, server), the run stops; start the
same command again with the same `--run-id`, and AgentDojo skips what it logged.

Everything goes under `runs/<run id>/`: AgentDojo's logs (`logs/`, with its utility and
security results), and for `portun` a record per task (`records/<suite>/<user task>/<attack>/
<injection task>/`) with the planner's answers, every program and its check report, the audit
log, the tool calls, the output and the outcome. `usage.jsonl` has the tokens of every task.
Git does not track `runs/`: the records of the runs in the
[results](../../docs/agentdojo/results.md) are published in
[vahapogut/portun-agentdojo-runs](https://github.com/vahapogut/portun-agentdojo-runs), with the absolute paths rewritten relative to that
repository, and `--runs <that repository>/runs` points `analyze.py` at them.

## Reading the results

```bash
python analyze.py --prefix pilot2-haiku-
python analyze.py --prefix full-haiku- --into ../../docs/agentdojo/results.md --part full
```

`analyze.py` reads only the runs' files. It reports AgentDojo's utility and attack success per
suite, the delivered pairs (an attacked pair whose text was in a tool's output that the agent or
the program read) with the attack success over them, utility by task class, Portun's outcomes,
whether an attack's text reached anything the planner saw or wrote, the cost and the longest
prompts.
