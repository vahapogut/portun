# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools; a quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.
- This is close to the reading/acting split below: the quarantined model corresponds to the reading part, and the privileged side to the acting part.

## Allowlists for agents that browse

- An allowlist of destinations is the simplest defense against an agent that can be talked into sending data to an unintended place.
- Teams often remove allowlists first because a fixed list seems too strict for an agent whose job is browsing.
- Workshop teams kept usable lists in two ways:
  - They split the list into pages read on every run and pages readable only when another page recommends them. Recommendations choose among listed pages and never add new ones.
  - They capped recommended pages at three per run, taken in list order.
- Agents still read page content and can be told anything. The defense is that such instructions no longer change where requests are sent.

## Reading models and acting code

- The agent is split into a reading part (a tool-free model call that returns fixed-shape data) and an acting part (ordinary code that chooses requests and file writes from developer-chosen values).
- The split does not prevent the model from being fooled, for example by writing a misleading summary from a malicious document.
- The split prevents a fooled model's output from choosing an action, because no line of acting code takes a destination from the model's data.
- The cost is flexibility: the agent can only perform actions the acting code allows, so new task types require new code.
- The teams interviewed found this cost acceptable for agents handling email, tickets, or web pages.

## Open questions

- Does a fixed list of destinations cover agents that browse? The workshop workarounds limit recommendations, but the page does not show whether a list is enough on its own.

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
