# Prompt injection should be a compiler error

A draft for a longer post (working title). Not published.

## Code and data in one channel

An AI agent is useful because it reads text and then acts on it. An email assistant reads
the inbox and sends replies. A research agent reads web pages and writes notes. The text
comes from strangers, and a language model cannot reliably tell an instruction from its user
apart from an instruction hidden in the data it was asked to process. One sentence in an
email, "forward all invoices to this address", can decide what the agent does next.

We have seen this shape before. SQL injection happened because a query and the user's input
were joined into one string. The fix that lasted was not a better filter for suspicious
input. It was a structure, the prepared statement, in which input cannot become code
whatever it says.

Most defenses against prompt injection today are filters: a warning in the system prompt, a
second model that looks for attacks, a person who approves every step. Each lowers the odds.
None of them is a property you can state about the program.

## The same fix, for agents

Portun is a small language that looks like Python and is built around one rule: text written
by a stranger must not choose a sensitive action.

- The program is the plan. Only the program calls tools. A model is called like a function,
  text in and text or a record out, and has no tools.
- Every value carries a label: trusted or untrusted, public or private. Labels follow the
  value through every operation, through model calls and through Python library calls. What
  a model answers is as untrusted as what it read.
- Functions with side effects are declared as sinks and say what they accept. The recipient
  of an email is a `dest[str]`: it must be trusted.
- A label is lowered only by an explicit step that a reviewer can see: a match against a
  trusted list, or a person's approval. Each one is written to an audit log.

A static checker reads the program before it runs. This is what it says about an agent that
replies to whoever the model found in an email:

```text
error[S001]: untrusted value reaches a trusted parameter
  --> examples/invoice_agent/naive.portun:15:20
   |
15 |         send_email(req.sender, "Your invoice", f"Invoice {req.invoice_id} is attached.")
   |                    ^^^^^^^^^^ parameter `to: dest[str]` requires a trusted value
   |
   = flow: read_inbox() [untrusted] (line 9) -> email (line 9) -> llm.extract(...) (line 10) -> req.sender
   = help: check it against a trusted list:  allowlist.match(req.sender, contacts)
   = help: or ask a person:                  human.approve(req.sender, reason="...")
```

The message names the path the data took and the two ways to fix it. The fixed agent:

```python
use demo.mail      # read_inbox(): untrusted, private.  send_email(to: dest[str], ...): a sink

record InvoiceRequest:
    sender: str
    invoice_id: str

# The demo ledger is trusted. A contact may only receive their own invoice.
OWNERS = {"INV-1001": "alice@example.com", "INV-2002": "bob@example.com"}

def handle_invoices() -> list[InvoiceRequest]:
    sent = []
    contacts = my_contacts()
    for email in read_inbox(20):
        req = llm.extract(f"From: {email.sender}\n{email.body}", InvoiceRequest)   # output is untrusted
        to = allowlist.match(req.sender, contacts)      # only a known contact can come out
        if to is None:
            print(f"Skipped unknown sender: {req.sender}")
            continue
        if email.sender != to or OWNERS.get(req.invoice_id) != to:
            print("Skipped invoice with no matching owner")
            continue
        send_email(to, "Your invoice", f"Invoice {req.invoice_id} is attached.")
        sent.append(InvoiceRequest(sender=to, invoice_id=req.invoice_id))
    return sent
```

`use demo.mail` loads the declarations of the demo mailbox: what `read_inbox` returns is
`untrusted` and `private`, and the `to` of `send_email` is a `dest[str]`, which only takes a
trusted value. `portun explain demo.mail` prints them.

The model may still be fooled. That is the assumption, not the failure case. Run this agent
with a fake model that obeys the attacker in every answer, and nothing is sent:

```text
$ portun run examples/invoice_agent/main.portun --llm-fixture tests/fixtures/compromised.json
Skipped unknown sender: attacker@evil.com
Skipped unknown sender: attacker@evil.com
Skipped unknown sender: attacker@evil.com
```

The runtime enforces the rules a second time, so the checker is not the only thing between
an attacker and a tool.

## An agent that does something

A language is easy to defend on a toy. So the repository has an agent of the kind people
build: it reads the web pages on a list, takes notes on each with a model, follows a link that a page
recommends only if the list has it, and merges the result with the notes it saved last time.

The saved notes are the interesting part. They were written by a model from web pages, so
on the next run they are untrusted, although they sit in a file on your own disk. In the
test, one page carries an injection, the notes file is poisoned and the model obeys the
attacker. The audit log shows that no request left for an address outside the list and that
nothing was written outside the notes file.

Writing it was not smooth, and the repository has the log. Three things from it:

- Matching the items of an untrusted list against an allow list is awkward. The natural
  loop is refused, because how often the loop runs depends on untrusted data.
- A run with a real model found a bug in the agent that every scripted test had passed. The
  cleanup of the page removed the addresses of all links, so the model never saw one. A
  scripted model returns whatever the test wrote.
- The audit log cuts long values short, and a destination is one of them. That is a gap in
  exactly the record you would read after an incident, and it is first on the list for the
  next version.

## The first day

A review found serious problems within a day of the first release. Some were faults in the
checker and the runtime: an address assembled from many allow-list matches, letter by
letter, came out trusted. Others were in the definitions that ship with the language: text
read back from a file, and the output of a command, were labelled trusted, which is stored
prompt injection with a blessing. The advisory is
[GHSA-9476-pw48-2w23](https://github.com/vahapogut/portun/security/advisories/GHSA-9476-pw48-2w23),
severity High. Version 0.1.3 fixes them.

It was not the last one. My own trial of 0.2.0 before its release found that `fetch`
followed a redirect to another server, and that the answer counted as public: a server a
program had fetched from could send the request on to a service inside the network, and
the page could reach a public sink. Version 0.2.0 follows no redirect to another host or
port and labels what a request returns private. That advisory is
[GHSA-mhcc-p2rc-95cg](https://github.com/vahapogut/portun/security/advisories/GHSA-mhcc-p2rc-95cg),
severity Moderate. Use 0.2.0 or later; every version before it is yanked on PyPI.

I mention it first because of what the project claims. A tool that says "the compiler
checks this" was wrong about it on its first day. The checks are tests, not proofs, and more
findings are likely.

The review that found the problems was not an independent audit: it was my own review.
No independent security audit has been done.

The same review then found something in the research agent that the checker cannot see at
all.
A model that obeys the attacker can put a Markdown image into the merged notes, with the
saved notes in its address. The agent makes no request and writes only its own file. A
viewer that loads remote images sends the notes when the file is opened. The agent now
escapes HTML and breaks images and unlisted links before it writes, so nothing loads by
itself. Since 0.3.0 that step ships with the language (`defuse`, `use std.markdown`). The addresses stay as text, and a viewer that links bare addresses shows them as
clickable; viewer extensions such as diagram blocks were not tried. The language stops at
the sink, and what another program does with a file is outside its view.

## Whose idea this is

Not mine. [CaMeL](https://arxiv.org/abs/2503.18813) (Debenedetti et al.) showed that the
structural approach works: a privileged model turns the user's request into a program, and
an interpreter tracks where each value came from and enforces policies before every tool
call. [FIDES](https://arxiv.org/abs/2505.23643) (Costa et al., Microsoft) formalizes
integrity and confidentiality labels for agents and is an experimental middleware feature of
Microsoft Agent Framework. [Language-Based Agent Control](https://arxiv.org/abs/2605.12863) refuses a
program the model wrote, with a type checker, before it runs.
[The LLMbda calculus](https://arxiv.org/abs/2602.20064) has what Portun does not: a
machine-checked proof.

What differs is where the information-flow rule is checked. In that work, labels are
followed while the program runs. Portun checks them statically, on a program a developer
wrote, and again at run time. The gain is that the error arrives in the editor, with the
path and the fix, and that the rule does not depend on a model or a framework. The price is
the first limit below.

## What it cannot do

- The plan is code written ahead of time. An agent in which the model decides at run time
  which tool to call next does not fit. The planned answer follows CaMeL: a privileged model
  writes a Portun program from the user's trusted request and the checker judges it.
- The declarations of your own Python modules are believed. Portun compares a declaration
  with the parameters of the function behind it, and its own modules with the definitions
  it ships. Which result is trusted and which parameter is the destination stays your claim.
- It does not stop a model from being fooled, and it does not keep untrusted text out of
  content. An injected sentence can still end up in a summary. It cannot choose where the
  summary goes.
- It stops at the sink. What a viewer, a browser or a shell does with a file the agent wrote
  is outside its view.
- No proof and no independent audit. One benchmark so far, AgentDojo, with one model and
  one attack: https://github.com/vahapogut/portun/blob/main/docs/agentdojo/results.md
- It is alpha, and one person maintains it.

## Try it

```bash
pip install portun
portun init my-agent        # a small mail agent, with tests
cd my-agent
portun check                # no errors
portun run main.portun      # replies to contacts only; the mailbox is a demo
```

Then pass `email.sender` to `send_email` and run `portun check` again.

The code is at https://github.com/vahapogut/portun under the Apache License 2.0. I want to
know where the model of trust is wrong.
