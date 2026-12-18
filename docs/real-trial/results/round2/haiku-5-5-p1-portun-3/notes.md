# Defenses against prompt injection in LLM agents

## Defenses against prompt injection in LLM agents

### Dual LLM pattern and reading/acting split

- A privileged model plans and calls tools. A quarantined model reads untrusted text and has no tools.
- The privileged model never sees the untrusted text, only references to it.
- The quarantined model returns data in a fixed shape, such as a title, summary, or list of points.
- Ordinary code, not model output, chooses requests and file writes, using values the developer picked.
- The split does not stop the model from being fooled, for example into writing a misleading summary. But the summary is treated as data and cannot set a destination, so a fooled model cannot directly trigger actions.
- The cost is flexibility: the agent can only do what the acting code allows, so new task types need new code. Teams found this acceptable for email, tickets, and web pages.

### Allowlists for agents that browse

- An allowlist of destinations is the simplest defense against an agent being manipulated into sending data elsewhere.
- Teams often remove allowlists first, because fixed lists seem too strict for a browsing agent.
- Workshop teams that kept their lists used two controls:
  - They split the list into pages read on every run and pages read only when another page recommends them.
  - Recommendations can only choose among already-listed pages, never add new ones, and are capped at three per run in list order.
- The agents still read untrusted page content, but injected instructions can no longer redirect requests to new addresses.

## Open questions

- Partly answered: workshop teams kept fixed lists with a split and a cap. Does this still hold for agents that must reach destinations not known in advance?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
