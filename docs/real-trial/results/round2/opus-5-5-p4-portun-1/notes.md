# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools. A quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.

## Labels for data an agent reads

- Every value the agent handles carries a label that answers two questions:
  - **Trusted?** Can the value be used to make decisions?
  - **Private?** May the value leave the machine?
- Default labels:
  - Text from web pages is untrusted.
  - The user's files are private.
- Derived values inherit the labels of all their inputs. A model's summary of untrusted and private inputs is both untrusted and private.
- Labels only help if every processing step preserves them.
- The policy is enforced at the last moment, when a value is about to be sent or written:
  - An untrusted value cannot choose the destination address.
  - A private value cannot go to a public place.
- A similar practice of putting a taint flag on every string has caught bugs early.

## Reading models and acting code

- The agent is split into two parts:
  - **Reading part:** a model call with no tools. It receives the untrusted document and returns structured data in a fixed shape, such as title, summary and list of points.
  - **Acting part:** ordinary code that decides which requests to make and which files to write. It uses values chosen by the developer, not by the model.
- The split does not stop prompt injection from fooling the model. A malicious document can still produce a misleading summary.
- It works by breaking the path from a fooled model to an action. Model output is treated as data, and no acting code takes a destination from it.
- The cost is flexibility:
  - The agent can only do what the acting code allows.
  - New tasks require new code.
  - Teams building agents for email, tickets or web pages found this acceptable.

## Open questions

- Does a fixed list of destinations cover agents that browse?
- How should labels work with caching? A cached answer can mix data from two users.

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
