# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools; a quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.
- A variant splits the agent into a tool-free reading model that returns data in a fixed shape (for example, a title, summary, and list of points) and ordinary acting code that chooses requests and file writes from developer-chosen values.
- The split does not stop the model from being fooled; a malicious document can still make it write a misleading summary. It does block the path from a fooled model to an action, because no acting code takes a destination from the summary.
- The cost is flexibility: the agent can only perform actions the acting code allows, so new task types need new code. The teams interviewed found this acceptable for email, ticket, and web page agents.

## Human approval

- Approval steps are common before sending emails, moving money, or deleting files, but teams disagree on how often to ask.
- Asking too often leads people to approve without reading; asking too rarely lets risky actions pass unchecked.
- Approvals work best when limited to cases where the agent would send data to an address that the data itself selected, shown with the address and reason in one line.
- A human approval is the place to lower the trust label of a value, such as marking an address taken from an email as safe to write to.
- Record approval decisions in the log.

## Open questions

- Does a fixed list of destinations cover agents that browse?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
