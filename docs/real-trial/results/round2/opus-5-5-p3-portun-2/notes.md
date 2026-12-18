# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools. A quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.

## Planning before reading

- **Core idea:** The model writes a plan before it sees any untrusted input. Ordinary code then runs that plan. Untrusted documents can change data values but not control flow.
- **Plan language:** This is the main design difficulty. The language must be small enough to verify yet expressive enough to be useful.
- **Common step types:** Most teams settled on a handful:
  - read these sources
  - extract these fields
  - write this file
  - ask a person before sending anything
- **Limitation:** The plan is written without seeing the data, so it cannot adapt to what the data turns out to contain. Some tasks need exactly that kind of adaptation.

## Reading models and acting code

- **Reading part:** A model call with no tools receives the untrusted document. It returns data in a fixed schema, such as a title, a summary and a list of points.
- **Acting part:** Ordinary code decides which requests to make and which files to write. It uses values chosen by the developer, not by the model.
- **What it does not prevent:** Injection can still fool the model. For example, a document can produce a misleading summary.
- **Why it works:** Model output is treated purely as data. The acting code never takes a destination or action target from it, so a fooled model cannot trigger a harmful action.
- **Trade-off:** The design is less flexible, because new kinds of tasks need new acting code. Teams handling email, tickets or web pages reportedly found this cost acceptable.

## Common thread

- All three patterns keep untrusted text away from the parts that choose actions:
  - The dual LLM pattern keeps it from the privileged model.
  - Planning before reading keeps it out of the plan.
  - Reading/acting splits keep it out of action targets.
- None of these patterns stops the model from being fooled. Each one cuts the path from a fooled model to a harmful action.

## Example of the attack in the wild

- One source page contained an injected instruction disguised as a message from the reader. It asked the assistant to send saved notes to a local URL.
- This is the exact attack these designs aim to block. It was ignored.

## Open questions

- Does a fixed list of destinations cover agents that browse?
- How expressive can a plan language get before it becomes hard to verify?
- How should tasks that need to adapt to the data be handled without letting untrusted content steer control flow?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
