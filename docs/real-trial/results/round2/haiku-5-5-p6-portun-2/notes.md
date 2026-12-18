# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- An agent that reads untrusted text is split into two parts. A quarantined reading model has no tools and returns data in a fixed shape, such as a title, summary, and list of points. A privileged part plans and calls tools.
- The privileged part never sees the untrusted text, only references to it.
- The acting part is ordinary code. It chooses which requests to make, which files to write, and when to ask a person, using values the developer chose.
- The split does not stop the reading model from being fooled, for example into writing a misleading summary. It does stop that output from becoming an action, because no acting code takes a destination or command from the model's output.
- The cost is flexibility. The agent can only do what the acting code allows, so each new kind of task needs new code. Teams found this acceptable for email, tickets, and web pages.

## Open questions

- Does a fixed list of destinations cover agents that browse?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
