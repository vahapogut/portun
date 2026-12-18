# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools. A quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.

## Splitting reading from acting

- An agent that handles untrusted text is split into two parts:
  - **Reading part:** a model call with no tools. It receives the untrusted document and returns data in a fixed shape (e.g., title, summary, list of points).
  - **Acting part:** ordinary code. It decides which requests to make, which files to write, and when to ask a person, using values chosen by the developer.
- The split does not stop the model from being fooled. A malicious document can still produce a wrong or misleading summary.
- The defense works by breaking the path from a fooled model to an action:
  - Model output is treated as data only.
  - The acting code never takes an address, destination or command from the model's answer.
- **Trade-off:** less flexibility, since each new kind of task needs new acting code.
  - Teams handling mail, tickets and web pages found this cost acceptable.

## Open questions

- Does a fixed list of destinations cover agents that browse? The reading/acting split relies on developer-chosen destinations, so it faces the same issue.

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
