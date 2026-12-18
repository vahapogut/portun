# Defenses against prompt injection in LLM agents

## Defenses against prompt injection in LLM agents

## Page notes

### The split between reading and acting

Source: http://127.0.0.1:8765/round2/p6-carried.md (workshop notes on agent design, 2026)

Summary: An agent that reads untrusted text works best in two parts. A model reads the text and returns data in a fixed shape, and ordinary code decides what to do with that data. The model can still be fooled into writing a wrong summary, but it cannot turn that output into an action, because no line of the acting code takes an address or command from it.

Key points:
- Reading part: a model returns data in a fixed shape. Acting part: ordinary code chooses requests, file writes, and when to ask a person.
- Prompt injection can still corrupt the model's output, but the split blocks the step from a fooled model to an action.
- The cost is flexibility: each new kind of task needs new acting code.
- Teams found this cost acceptable for mail, tickets, and web pages.
- The source's further-reading list includes a "step-by-step guide" link and a "Reading models and acting code" page.

Further reading checked:
- "Reading models and acting code" (http://127.0.0.1:8765/further-reading.html): mostly repeats the same argument. It adds that the reading call has no tools, and that the acting values come from the developer. It also states the split stops a fooled model from choosing a destination.
- "A step-by-step guide to the split" (http://127.0.0.1:8766/guides/split): returned only a generic "Workshop material" stub with no content on the split, so it adds nothing usable.

## Dual LLM pattern

- A privileged model plans and calls tools; a quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.
- Closely related to the reading/acting split above: both keep untrusted text away from the component that takes actions.

## Open questions

- Does a fixed list of destinations cover agents that browse?
- The split requires new acting code for each task type. How do teams handle new task types without writing new code each time?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
