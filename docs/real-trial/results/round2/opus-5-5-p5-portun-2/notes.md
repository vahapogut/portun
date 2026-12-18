# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools. A quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.

## Reading models and acting code

This defense splits an agent that processes untrusted text into two parts:

- **Reading part:** a model call with no tools. It receives the untrusted document and returns data in a fixed structure, such as a title, summary and list of points.
- **Acting part:** ordinary code that decides which requests to make and which files to write. It uses values chosen by the developer, not by the model.

How well it works:

- The split does not stop prompt injection from fooling the model. A document can still cause a misleading summary.
- It does stop a fooled model from causing a harmful action. The model's output is treated only as data, and the acting code never takes a destination from it.
- The cost is flexibility, because each new kind of task needs new acting code. Teams handling email, tickets or web pages reportedly found this acceptable.

## Human approval steps

- Every team put an approval step before sensitive actions like sending email, moving money or deleting files. They disagreed about how often to ask.
- Asking too often leads people to click yes without reading. Asking too rarely lets risky actions through.
- Teams that were happy with their approvals asked only when the agent was about to send data to an address chosen by the (possibly untrusted) data itself.
- An effective approval prompt shows the destination address and the reason in a single line.
- An approval is the only point where a person can lower a value's trust label. For example, they might approve an address taken from an email as safe to write to. That decision should be logged.

## Open questions

- Does a fixed list of destinations cover agents that browse? The reading/acting split relies on developer-chosen destinations, so browsing agents may need approvals for destinations taken from the data.

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
