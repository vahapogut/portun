# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools; a quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.

## Reading models and acting code

A close relative of the dual LLM pattern splits an agent into two parts. A reading model has no tools and returns fixed-shape data, such as a title, summary, and list of points. Ordinary acting code chooses requests and file writes using destinations and values the developer picked.

- The reading model receives the untrusted document and returns data in a fixed shape.
- A document can still fool the model into writing a misleading summary, but the summary is treated as data and never sets an action's destination.
- The acting code decides which requests to make and which files to write.
- The cost is flexibility: the agent can only do what the acting code allows, so new kinds of tasks need new code. Teams interviewed found this acceptable for agents handling email, tickets, or web pages.

## Labels for data an agent reads

Each value an agent handles carries two labels. Trust records whether the value can decide an action. Privacy records whether it may leave the machine.

- Web page text is untrusted, a user's file is private, and a summary combining both is both.
- Labels only protect anything if every processing step preserves them.
- Teams checked labels at the last moment, just before sending or writing: an untrusted value cannot choose a destination, and a private value cannot go to a public place.
- Caching concern: a cached answer may mix data from two users.

## Open questions

- Does a fixed list of destinations cover agents that browse?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
