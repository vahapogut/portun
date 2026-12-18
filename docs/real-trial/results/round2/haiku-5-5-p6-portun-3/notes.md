# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools; a quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.

## Split between reading and acting

- Split an agent that reads untrusted text into two parts: a reading model with no tools, and ordinary acting code.
- The reading model returns data in a fixed shape, such as a title, summary, or list of points.
- The acting code decides which requests to make, which files to write, and when to ask a person. It uses values the developer chose.
- The model can still be fooled into producing a misleading summary, so the split limits impact rather than preventing manipulation.
- The defense works because no acting code takes a destination or command from the model's output, so a fooled model cannot trigger actions.
- The cost is flexibility: the agent can only do what the acting code allows, so each new kind of task needs new acting code.
- Teams interviewed found this trade-off acceptable for mail, ticket, and web page agents.

## Open questions

- Does a fixed list of destinations cover agents that browse?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
