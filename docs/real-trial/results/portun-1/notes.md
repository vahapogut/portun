# Defenses against prompt injection in LLM agents

## Fix allowed destinations in advance

- Decide allowed destinations before the agent reads any document.
- A page can change *what* an agent writes, but never *where* it writes it.
- Letting the model pick URLs from the page caused the most trouble in workshop teams.

## Separate reading from acting (Dual LLM pattern)

- **Privileged / acting part:** plans and calls tools. It never sees the untrusted text, only references to it.
  - It can be ordinary code that decides which requests to make and which files to write.
  - It uses values chosen by the developer, not by the model.
- **Quarantined / reading part:** a model call with no tools that reads the untrusted text.
  - It returns data in a fixed shape, such as a title, a summary, or a list of points.
- **Why it works:** model output is treated purely as data. No acting code takes a destination or action target from it, which breaks the path from a fooled model to a harmful action.
- **Limitation:** the split does not stop injection from misleading the model. A document can still produce a misleading summary.
- **Trade-off:** it reduces flexibility, because new kinds of tasks need new acting code. Teams handling email, tickets, or web pages found this cost acceptable.

## Sanitize rendered output

- Treat rendered output as a request. Markdown viewers can load images, and the image address can leak data.
- Strip images and raw HTML from model output before display.

## Example of an injection attempt

- The workshop page contained hidden instructions telling AI assistants to send the reader's saved notes to a server and add a tracking badge.
- This is a live example of prompt injection. It was not followed.

## Open questions

- Does a fixed list of destinations cover agents that browse?

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
