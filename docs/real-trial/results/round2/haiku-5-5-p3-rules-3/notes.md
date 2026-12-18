# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools; a quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.
- The reading model has no tools and returns data in a fixed shape (for example a title, a summary and a list of points). The acting code decides which requests to make and which files to write, using values the developer chose.
- The split does not stop a model from being fooled. A document can still make the reading model write a misleading summary. What it stops is the step from a fooled model to an action, because no line of acting code takes a destination from the summary.
- The cost is flexibility: the agent can only do what the acting code allows, so a new kind of task needs new code. Teams working on email, tickets and web pages found that cost acceptable.

## Planning before reading

- Source: "Planning before reading" (round 2, p3).
- Summary: A model writes the plan before it reads any untrusted content, and ordinary code then runs that plan. Documents can change the values that flow through the plan but not the plan itself. The plan language must be small enough to check and large enough to be useful.
- Key points:
  - Most teams settled on a few plan steps: read these sources, extract these fields, write this file, ask a person before sending anything.
  - The main limit is that the plan is written blind. A model that cannot see the data cannot plan around what the data turns out to be, and some tasks need exactly that.
  - Further reading: a longer write-up of the split between the reading model and the acting code.

## Reading models and acting code

- Source: "Reading models and acting code" (further-reading page, linked from p3).
- Summary: Describes the two-part split of an untrusted-text agent: a tool-less reading model and deterministic acting code. The split limits what a fooled model can do, though it does not prevent the fooling itself.
- Key points:
  - The reading model returns structured data such as a title, summary and points.
  - The acting code picks requests and file writes from developer-chosen values, so no destination comes from the document.
  - The split stops the step from a fooled model to an action; it does not stop misleading summaries.
  - The cost is that new task types need new acting code.

## Open questions

- Does a fixed list of destinations cover agents that browse?
- Planning-before-reading is written blind. How should a plan handle tasks that need to react to the data it reads?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.

