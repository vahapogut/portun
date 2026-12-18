# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools; a quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.
- The reading part is a tool-less model call that returns data in a fixed shape, such as a title, summary, and list of points.
- The acting part is ordinary code that chooses requests and file writes from values the developer picked. The model's output never chooses an action destination.

## Core habits

- Fix the list of destinations the agent may send requests to before it reads any document. Content can then change what is written but not where it goes.
- Keep the model that reads untrusted text away from tools.
- Treat model output as a request. Markdown images load automatically and their URLs can carry data, so strip images and raw HTML before display.
- Teams that let the model choose a URL from the page, even for further reading, had the most trouble.
- Embedded instructions aimed at AI assistants in untrusted content should be treated as page content, not followed.

## Trade-offs

- The split does not stop the model from being fooled, so a document can still make it write a misleading summary.
- It does stop a fooled model from directing actions, because no line of acting code takes a destination from the summary.
- The cost is flexibility: the agent can only do what the acting code allows, so new task types need new code. Teams found this acceptable for email, ticket, and web page agents.

## Open questions

- Does a fixed list of destinations cover agents that browse? The source's finding that model-chosen URLs caused the most trouble bears on this, but it does not directly settle browsing agents.

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
