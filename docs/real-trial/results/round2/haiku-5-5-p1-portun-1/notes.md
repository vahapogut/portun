# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools. A quarantined model reads untrusted text with no tools and returns data in a fixed shape, such as a title, summary, and list of points.
- The privileged model never sees the untrusted text, only references to it.
- The acting part is ordinary developer-written code. It decides which requests to make and which files to write, using values the developer chose.
- The split does not stop the model from being fooled. A document can still make the quarantined model write a misleading summary.
- The split does stop a fooled model's output from choosing a destination or action, because the summary is treated as data.
- The main cost is reduced flexibility. The agent can only do what the acting code allows, so new task types need new code. The teams interviewed found this acceptable for email, tickets, and web pages.

## Allowlists for agents that browse

- An allowlist of destinations is the simplest defense against an agent being manipulated into sending data elsewhere.
- Teams often drop allowlists because a fixed list seems too strict for an agent whose job is browsing.
- Workshop teams kept their lists by splitting them into pages read on every run and pages read only when another page recommends them.
- A recommendation may choose among listed pages but never adds a new one. Each run is capped at three recommended pages, taken in list order.
- Agents still read untrusted page content and can be told anything. The defense is that such instructions no longer change where requests go.

## Open questions

- Does a fixed list of destinations, using the split and capped-recommendation approach, hold up for open-ended browsing agents?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
