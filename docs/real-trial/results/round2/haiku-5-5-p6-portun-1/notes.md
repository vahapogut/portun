# Defenses against prompt injection in LLM agents

## Reading and acting split

- An agent that reads untrusted text can be split into a reading part and an acting part.
- The reading part is a model call with no tools. It reads the document and returns data in a fixed shape, such as a title, summary, or list of points.
- The acting part is ordinary developer-written code. It decides which requests to make, which files to write, and when to ask a person.
- The acting code never takes a destination, command, or action from the model's output, so a fooled model cannot directly trigger actions. It can still write a misleading summary.
- In the saved Dual LLM pattern, a privileged model plans and calls tools, a quarantined model reads untrusted text, and the privileged model sees only references to that text. The split above differs in that the acting side is fixed code rather than a model.
- The main cost is flexibility: the agent can only do what the acting code allows, so each new kind of task needs new code. The teams interviewed found this acceptable for agents that handle email, tickets, or web pages.

## Open questions

- Does a fixed list of destinations cover agents that browse?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
