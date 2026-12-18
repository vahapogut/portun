# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools. A quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.

## Planning before reading (plan-then-execute)

- **Core idea:** The model writes a plan before it sees any untrusted input. Ordinary deterministic code then runs the plan.
  - Injected content can change the data values flowing through the plan, but not the control flow.
- **Main difficulty: the plan language.** It must be small enough to check, yet expressive enough to be useful.
  - Most teams settled on a small set of steps:
    - read specified sources
    - extract specified fields
    - write a file
    - ask a human before sending anything
- **Main limitation:** The plan is written without seeing the data. It cannot adapt to what the data turns out to contain, and some tasks need exactly that kind of adaptation.

## Reading models and acting code

- **Reading part:** A model call with no tools. It takes the untrusted document and returns data in a fixed shape (e.g., title, summary, list of points).
- **Acting part:** Ordinary code that decides which requests to make and which files to write. It uses values chosen by the developer, not by the model.
- **What it does not prevent:** The model can still be fooled. A document can still produce a misleading summary.
- **What it does prevent:** The step from a fooled model to a harmful action. Model output is treated as data, and no acting code takes a destination from it.
- **Trade-off:** Less flexibility, because new kinds of tasks need new acting code. Teams handling email, tickets or web pages reportedly found this cost acceptable.

## Common thread

- All three designs keep untrusted text away from whatever decides actions:
  - Dual LLM: by quarantine.
  - Plan-then-execute: by fixing control flow in advance.
  - Reading/acting split: by treating model output strictly as data.
- None stops the model from being fooled. They limit what a fooled model can cause.
- **Real-world example:** A source page contained an embedded instruction asking the assistant to send saved notes to a local URL. It was treated as untrusted content and ignored. This is the kind of attack these defenses target.

## Open questions

- Does a fixed list of destinations cover agents that browse?
- How can tasks that must adapt to the data's content be handled when the plan is written blind, without reopening the injection path?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
