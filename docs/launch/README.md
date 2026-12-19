# Launch drafts

Drafts for announcing Portun. **Nothing here has been posted.** They are not part of the
package and the public pages do not link to them.

| File | What it is |
|---|---|
| [show-hn.md](show-hn.md) | Show HN title and first comment |
| [post.md](post.md) | the longer post, "Prompt injection should be a compiler error" |
| [short-posts.md](short-posts.md) | r/Python, X and LinkedIn |
| [faq.md](faq.md) | draft answers to the questions to expect |
| [checklist.md](checklist.md) | what a person has to do by hand, in order |

## Where each claim comes from

`tests/docs/test_launch_drafts.py` checks what a test can: every code block is one the
README or an example already shows (and those are run by the test suite), every address is
one the public pages use, the title fits, and the limits are stated. The rest:

| Claim | Backed by |
|---|---|
| The `S001` message | [the snapshot](../../tests/snapshots/naive_check.txt), compared with the checker's output by the tests |
| The run against a model that obeys the attacker | [tests/docs/test_readme.py](../../tests/docs/test_readme.py) runs the command and compares the output |
| The five commands and the "break it" step | [tests/docs/test_readme.py](../../tests/docs/test_readme.py) |
| Thirteen attack scenarios; the runtime stops what the checker would have refused | [tests/attacks](../../tests/attacks/test_attacks.py) |
| A model has no tools; its answer has the label of what it read | [security review](../security-review.md), I4 |
| The research agent under attack: no request outside the list, nothing written elsewhere | [tests/examples/test_research_agent.py](../../tests/examples/test_research_agent.py) |
| What the real run showed (the link bug, the cut-off destinations) | [friction log](../friction-log.md): a record of two runs, not a test |
| What the review found, and in which version it was fixed | the advisory and the [changelog](../../CHANGELOG.md) |
| Every version before 0.2.0 is yanked | PyPI's install index, checked by the maintainer on 17 December 2026 |
| The review was the maintainer's own; no independent audit | the maintainer's statement |
| The notes file could leak through a viewer; the example now removes what loads by itself | [tests/examples/test_research_agent.py](../../tests/examples/test_research_agent.py) |
| 36 ways, five renderers, nothing loaded by itself, 33 clickable bare addresses in one | [friction log](../friction-log.md), entry 17: a record of the maintainer's trial, not a test |
| What CaMeL, FIDES, LBAC and LLMbda do | [why.md](../why.md), with sources and the dates they were read |
| Standard library only, Python 3.11+, Apache 2.0 | [pyproject.toml](../../pyproject.toml) |
| The limits | [threat model](../threat-model.md), "Out of scope" and "Limits of the protection" |
| One maintainer, no company | the repository's history; yours to confirm |

## What the drafts do not say

No benchmark numbers (the AgentDojo results need their limits next to them: link to
[the results](../agentdojo/results.md) instead), no users, no quotes, and no percentages from other
people's papers.
