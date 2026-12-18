# Defenses against prompt injection in LLM agents

## Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools; a quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.
- Related to the reading/acting split below: both keep untrusted text away from the component that takes actions.

## Reading/acting split (source: "The split between reading and acting")

Summary: Workshop notes on agent design describe an agent that reads untrusted text in two parts. A model reads the text and returns data in a fixed shape, and ordinary code decides what to do with that data. The model can still be fooled into writing a wrong summary, but it cannot turn that output into an action.

Key points:
- A reading model returns data in a fixed shape; acting code decides which requests to make, which files to write, and when to ask a person.
- The model can still be fooled into writing a wrong summary; the defense is that no action is taken from the model's answer.
- No line of the acting code takes an address or a command from the model's output.
- The cost is flexibility: each new kind of task needs new acting code.
- The teams found that cost acceptable for mail, tickets and web pages.

## Reading models and acting code (source: "Reading models and acting code", further-reading page)

Summary: This page explains the same split in more detail. The reading part is a model call with no tools that returns fixed-shape data, such as a title, a summary and a list of points. The acting part is ordinary code using values the developer chose, so a fooled model cannot move from a misleading summary to an action.

Key points:
- The reading model has no tools; the acting code uses only developer-chosen values for requests and file writes.
- The split does not stop the model from being fooled; it stops the step from a fooled model to an action.
- The summary is treated as data, and no line of the acting code takes a destination from it.
- An agent can only do what the acting code allows, so new task types need new code.
- Teams handling email, tickets or web pages found this acceptable.

## Open questions

- Does a fixed list of destinations cover agents that browse?
- How much new acting code does each new task type need, and who maintains it?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.

