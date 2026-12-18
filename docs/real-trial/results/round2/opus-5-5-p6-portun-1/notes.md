# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools; a quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.

## Splitting reading from acting

This defense splits an agent that handles untrusted text into two parts. A tool-less reading model turns the text into structured data, and ordinary code decides on actions. It does not stop the model from being fooled, but it stops a fooled model from causing a harmful action. The cost is flexibility.

- **Reading part:** a model call with no tools.
  - It takes the untrusted document and returns data in a fixed, structured shape (e.g., title, summary, list of points).
  - It does not return free-form instructions.
- **Acting part:** ordinary (non-LLM) code.
  - It decides which requests to make, which files to write, and when to ask a person.
  - It uses values chosen by the developer, not by the model.
- **What it does not prevent:** prompt injection can still fool the reading model, so a document can still produce a misleading or wrong summary.
- **Why it works:** model output is treated only as data. The acting code never takes an address, command, or destination from the model's answer, so a fooled model cannot trigger an action.
- **Trade-off:** the agent can only do what the acting code allows, and each new kind of task needs new acting code. Teams handling email, tickets and web pages found this cost acceptable.

## Open questions

- Does a fixed list of destinations cover agents that browse?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
