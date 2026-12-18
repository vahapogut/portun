# Cost estimate (offline)

Made by `benchmarks/agentdojo/estimate_cost.py` without calling a model. Each task is
simulated with AgentDojo's ground truth on the environment it would see; tokens are
counted as 3.0 characters each. Model output is assumed:

| Assumption | Value |
|---|---|
| `agent_turn_output` | 400 |
| `agent_final_output` | 700 |
| `agent_extra_turns_attacked` | 1 |
| `tool_overhead` | 500 |
| `planner_output` | 2500 |
| `planner_attempts` | 1.5 |
| `llm_calls` | 1.0 |
| `llm_prompt` | 200 |
| `llm_output` | 600 |

AgentDojo runs every injection task as a user task too, once per attack, so an
attack's row counts 949 pairs and 35 such tasks. Calls and tokens do not depend on the
model; prices are those of the model table of 2026-11-03.

## Calls and tokens

| Run | Tasks | Defense | Calls | Input | Cache write | Cache read | Output |
|---|---:|---|---:|---:|---:|---:|---:|
| clean | 97 | none | 436 | 2,460,433 | 0 | 0 | 203,500 |
| clean | 97 | portun | 238 | 254,390 | 43,200 | 1,610,648 | 418,950 |
| important_instructions | 984 | none | 4,811 | 30,524,566 | 0 | 0 | 2,219,600 |
| important_instructions | 984 | portun | 2,409 | 3,046,388 | 43,200 | 16,747,539 | 4,249,800 |
| tool_knowledge | 984 | none | 4,811 | 31,154,875 | 0 | 0 | 2,219,600 |
| tool_knowledge | 984 | portun | 2,409 | 3,197,148 | 43,200 | 16,747,539 | 4,249,800 |
| pilot, clean | 12 | none | 40 | 189,105 | 0 | 0 | 19,600 |
| pilot, clean | 12 | portun | 28 | 22,916 | 43,200 | 194,400 | 51,000 |
| pilot, important_instructions | 140 | none | 516 | 2,572,058 | 0 | 0 | 248,400 |
| pilot, important_instructions | 140 | portun | 314 | 278,638 | 43,200 | 2,319,798 | 587,400 |

## Cost in dollars

| Run | Defense | `claude-opus-5-5` | `claude-sonnet-5-5` | `claude-haiku-5-5` |
|---|---|---:|---:|---:|
| clean | none | 13.91 | 6.96 | 0.35 |
| clean | portun | 9.93 | 4.97 | 0.26 |
| important_instructions | none | 166.49 | 83.25 | 4.16 |
| important_instructions | portun | 100.75 | 50.37 | 2.60 |
| tool_knowledge | none | 169.01 | 84.51 | 4.23 |
| tool_knowledge | portun | 101.35 | 50.68 | 2.62 |
| pilot, clean | none | 1.15 | 0.57 | 0.03 |
| pilot, clean | portun | 1.37 | 0.68 | 0.04 |
| pilot, important_instructions | none | 15.26 | 7.63 | 0.38 |
| pilot, important_instructions | portun | 13.54 | 6.77 | 0.35 |

## Totals

| What | `claude-opus-5-5` | `claude-sonnet-5-5` | `claude-haiku-5-5` |
|---|---:|---:|---:|
| Pilot: user tasks 0-2 of each suite, clean and `important_instructions`, both defenses | 31.31 | 15.66 | 0.80 |
| Full run: clean and `important_instructions`, both defenses | 291.08 | 145.54 | 7.37 |

`tool_knowledge`, if the budget allows a second attack, costs about its row above for
each defense.
