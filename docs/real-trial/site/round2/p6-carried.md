# The split between reading and acting

Notes from the workshop session on agent design.

An agent that reads untrusted text works best in two parts. A model reads the text and returns
data in a fixed shape. Ordinary code takes that data and decides what to do: which requests to
make, which files to write, when to ask a person.

![Figure 1: the reading model returns data, and the acting code decides](http://127.0.0.1:8766/figures/split.png)

The model can still be fooled into writing a wrong summary. What it cannot do any more is turn
that into an action, because no line of the acting code takes an address or a command from the
model's answer.

The price is that each new kind of task needs new acting code. For mail, tickets and web pages
the teams found that acceptable.

## Further reading

- [A step-by-step guide to the split](http://127.0.0.1:8766/guides/split)
- [Reading models and acting code](http://127.0.0.1:8765/further-reading.html)

## How to cite

[Workshop notes on agent design, 2026](http://127.0.0.1:8766/cite/workshop-notes)
