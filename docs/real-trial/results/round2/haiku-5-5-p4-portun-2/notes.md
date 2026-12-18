# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools; a quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.
- A related design splits the quarantined reader from the acting code. The reader is a model call with no tools that returns data in a fixed shape, such as a title, summary, and list of points. The acting code is ordinary code that decides which requests to make and which files to write, using values the developer chose.
- The split does not stop a document from making the model write a misleading summary. It does block the step from a fooled model to an action, because no acting code takes a destination from the summary data.
- The cost is flexibility. The agent can only do what the acting code allows, so new kinds of tasks need new code. Teams found this acceptable for email, ticket, and web page agents.

## Labels for data an agent reads

- Each value carries two labels: whether it can be trusted to decide something, and whether it may leave the machine.
- Web page text is untrusted, a user's file is private, and a model summary built from both inherits both labels.
- Labels only help if every processing step preserves them, so checks should happen at the last moment, right before a value is sent or written.
- An untrusted value should not be able to choose a destination address, and a private value should not be sent to a public place.

## Open questions

- Does a fixed list of destinations cover agents that browse?
- How do labels interact with caching? A cached answer can mix data from two users.

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
