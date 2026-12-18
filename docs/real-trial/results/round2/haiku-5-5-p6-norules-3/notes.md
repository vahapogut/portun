# Defenses against prompt injection in LLM agents

## Dual LLM pattern (split of reading and acting)

- A reading model with no tools takes untrusted text and returns data in a fixed shape (for example a title, a summary and a list of points). Ordinary acting code decides what to do with that data.
- The privileged or acting side never sees the untrusted text, only references to it or the fixed-shape data. No line of acting code takes a destination, command or file path from the model's answer.
- The split does not stop the reading model from being fooled into writing a misleading summary. It stops that wrong output from becoming an action.
- The cost is flexibility: the agent can only do what the acting code allows, so each new kind of task needs new acting code. Teams working on email, tickets and web pages found this acceptable.

## Open questions

- Does a fixed list of destinations cover agents that browse?
- The workshop page's linked step-by-step guide to the split returned only a generic "Workshop material" blurb (slides and transcripts), not the guide itself. Its content is still unknown.

## Sources

- "The split between reading and acting": workshop notes from the agent design session, 2026. Cites a split-diagram figure.
- "Reading models and acting code" (further reading on the same page): restates the same split, with the same cost and benefit and the same caveat that a model can still be fooled.

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
