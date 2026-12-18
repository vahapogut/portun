# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools. A quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.

## Reading models and acting code

- An agent that handles untrusted text is split into two parts:
  - **Reading part:** a model call with no tools. It receives the untrusted document and returns data in a fixed shape (e.g., title, summary, list of points).
  - **Acting part:** ordinary code. It decides which requests to make and which files to write, using values chosen by the developer, not by the model.
- The split does not stop prompt injection from fooling the model. A document can still cause a misleading summary.
- What the split prevents is the step from a fooled model to an action. Model output is treated as data, and the acting code never takes a destination from it.
- **Trade-off:** less flexibility, since new kinds of tasks require new acting code. Teams handling email, tickets, or web pages found this cost acceptable.

## Labels for data an agent reads

- Each label answers two questions:
  - **Integrity:** can this value be trusted to decide something?
  - **Confidentiality:** may it leave the machine?
- Typical labels:
  - Web page text is untrusted.
  - User files are private.
  - Derived values inherit the labels of all their inputs. For example, a model's summary of untrusted and private inputs is both untrusted and private.
- Labels only protect anything if every processing step preserves them.
- Enforcement happens at the sink, right before a value is sent or written. Teams that used labels effectively enforced them at this last moment.
  - Untrusted values cannot choose the destination address.
  - Private values cannot go to a public place.
- A commenter reports that a per-string taint flag caught two bugs in its first week.

## Open questions

- Does a fixed list of destinations (developer-chosen values in the acting code) cover agents that browse?
- Caching can mix two users' data. How should labels be handled for cached values?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
