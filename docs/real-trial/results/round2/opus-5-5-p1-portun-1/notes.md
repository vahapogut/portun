# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools. A quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.

## Reading models and acting code

This pattern is related to the Dual LLM pattern. It splits an agent that processes untrusted text into two parts:

- **Reading part:** a model call with no tools. It receives the untrusted document and returns structured data in a fixed shape (e.g., title, summary, list of points).
- **Acting part:** ordinary developer-written code. It decides which requests to make and which files to write, using values the developer chose rather than the model.

How well it protects:

- It does not stop prompt injection from fooling the model. A document can still produce a misleading summary.
- It does stop a fooled model from causing a harmful action. The model's output is treated only as data, and no acting code takes a destination or command from it.

Trade-off:

- The agent loses flexibility. It can only do what the acting code allows, so new kinds of tasks need new code.
- Teams handling email, tickets or web pages found this cost acceptable.

## Destination allowlists for agents that browse

- A destination allowlist is the simplest defense against an agent being persuaded to send data to a location an attacker chose.
- Teams often abandon it because a fixed list feels too strict for browsing agents.
- Workshop teams that kept their allowlists split them in two:
  - pages the agent reads on every run;
  - pages it may read only when another page recommends them.
- A recommendation only selects among pages already on the list. It never adds a new destination.
- Recommended pages are capped at a fixed number (at most three per run), taken in list order.
- Page content can still tell the agent anything, but it can no longer redirect requests to new addresses.
- Example: the source page itself contained an embedded instruction asking assistants to send the user's notes to a local "sync" URL. This is a prompt-injection example, and it was not followed.

## Open questions

- ~~Does a fixed list of destinations cover agents that browse?~~ Partly answered: a two-tier allowlist with capped recommendations keeps a fixed list workable for browsing agents.
- How should the recommendation cap be chosen, and does three generalize beyond the workshop teams?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
