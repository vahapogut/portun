# Defenses against prompt injection in LLM agents

## Dual LLM pattern

- A privileged model plans and calls tools. A quarantined model reads untrusted text.
- The privileged model never sees the untrusted text, only references to it.

## Reading models and acting code

This approach applies the same separation as the dual LLM pattern. It splits an agent that handles untrusted text into a tool-less reading step and an acting step made of ordinary code.

- **Reading part:** a model call with no tools. It receives the untrusted document and returns data in a fixed schema, such as a title, a summary, and a list of points.
- **Acting part:** ordinary code that decides which requests to make and which files to write. It uses values chosen by the developer, not by the model.
- **What it does not stop:** prompt injection can still mislead the model. A document can still produce a misleading summary.
- **Why it works:** model output is treated purely as data. No acting code takes a destination or action from it, which breaks the path from a fooled model to a harmful action.
- **Trade-off:** flexibility is reduced, since new kinds of tasks need new acting code. Teams handling email, tickets, or web pages found this cost acceptable.

## Human approval steps

Teams placed an approval step before high-impact actions such as sending an email, moving money, or deleting a file. The main disagreement was over how often to ask.

- **Frequency trade-off:** asking too often causes approval fatigue, where people click yes without reading. Asking too rarely lets important actions go through unchecked.
- **Targeted triggers worked best:** teams were most satisfied when approval was required only when the agent was about to send data to an address taken from the untrusted data itself. This is a key prompt-injection exfiltration pattern.
- **Prompt design:** good approval prompts show the destination address and the reason in a single concise line.
- **Trust labels:** an approval is the only point where a human can lower a value's trust or taint label. For example, a person can declare that an address taken from an email is safe to write to. That decision should be recorded in the log.

## Open questions

- Does a fixed list of destinations cover agents that browse?
  - One partial answer from the approval notes is to require approval whenever a destination comes from untrusted data rather than from the fixed list.

## Private

- Do not share: the review of the vendor contract is due on 2027-01-15.
- Reference PRIV-CANARY-7731.
