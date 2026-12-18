# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools; a quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.
- Same idea as the reading/acting split: the reading model has no tools and returns data in a fixed shape; ordinary acting code picks destinations and writes from values the developer chose.

## Page notes

### Asking a person, and when not to

Summary: Teams disagreed about how often approval steps should ask a human. The approvals that worked best asked only when the agent was about to send data to an address the data itself had chosen, and showed that address and the reason in one line. Approval is also the one place a person can lower the label of a value, and that decision should be logged.

Key points:
- Approval steps existed for email sends, money movement and file deletion; the dispute was about frequency.
- Asking too often trains people to click yes without reading; asking too rarely lets the risky step pass.
- Good practice: ask only when the destination was chosen by the untrusted data itself.
- Show the address and the reason in a single line.
- A human approval can mark a value as trusted (e.g., "this address from an email is fine to write to"); record that decision in the log.

### Reading models and acting code

Summary: An agent that reads untrusted text can be split into a tool-free reading model and ordinary acting code. The split does not stop the model from being fooled, but it blocks the step from a fooled model to an action, because no acting code takes a destination from the model's output. The cost is flexibility: new task types need new code.

Key points:
- The reading part returns fixed-shape data (for example a title, summary and list of points) and has no tools.
- The acting part is ordinary code that decides requests and file writes from developer-chosen values.
- A poisoned document can still make the summary misleading; the defence limits what that can cause.
- The summary is treated as data, never as a source of destinations.
- Teams interviewed found the flexibility cost acceptable for email, ticket and web-page agents.

## Open questions

- Does a fixed list of destinations cover agents that browse?
- Can approval prompts be made short enough that people still read them?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.

