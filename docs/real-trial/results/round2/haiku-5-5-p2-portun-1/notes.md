# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- An agent that processes untrusted text is split into two parts: a reading model and acting code (or a privileged model that plans and calls tools).
- The reading model is a model call with no tools. It reads untrusted text and returns data in a fixed shape, such as a title, summary, and list of points.
- The privileged part never sees the untrusted text, only references to it.
- The split does not stop the model from being fooled by a malicious document, so the reading model can still write misleading output.
- The split does stop a fooled model from taking actions. The acting code chooses destinations from developer-set values, not from the model's output.
- The cost is flexibility: the agent can only do what the acting code allows, so new task types need new code. Teams interviewed found this acceptable for email, tickets, and web pages.

## Markdown image exfiltration

- Rendering a Markdown image loads it, which sends a request to the address the image names.
- A model writing an image chooses that address, so the address can carry data the model has seen.
- Recommended fix: remove images, raw HTML, and link definitions from model output before showing it.
- Keep links only to addresses you chose. A bare address may become a clickable link but is not loaded automatically.
- Teams that checked their chat interface still missed the same risk in a notes export.

## Open questions

- Does a fixed list of destinations cover agents that browse?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
