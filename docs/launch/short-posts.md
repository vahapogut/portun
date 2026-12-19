# Short versions (drafts)

Not posted. Each one states the limits and names the advisory, because a short post that
leaves them out would claim more than the project can back.

## r/Python

**Title:** Portun: a Python-like language that refuses agent programs open to prompt injection (alpha)

**What it does.** Portun is a small language with Python's syntax for the part of an AI
agent that reads text from strangers and then acts. Every value carries a label (trusted or
untrusted, public or private), functions with side effects say what they accept, and a
static checker refuses a program in which untrusted text could choose a recipient, a URL, a
path or a command. The runtime checks again. A model is called like a function and has no
tools, and its answer is as untrusted as what it read.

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

**How it relates to Python.** The interpreter is written in Python 3.11+ with the standard
library only. Your own Python modules are called through declared `extern` functions, and
pure modules such as `re` or `json` run in a window where network access, subprocesses and
file writes are blocked.

**Target audience.** People who build agents that read email, tickets or web pages and act
on them, and who want to try the idea. It is alpha and not for production.

**Comparison.** It builds on CaMeL (Debenedetti et al.) and FIDES (Costa et al.), which
track where an agent's data came from while it runs. Portun checks the same kind of rule
before the program runs, on a program a developer wrote, and again at run time.

**Limits.** The plan is code written ahead of time, so an agent where the model picks the
next tool at run time does not fit yet. The declarations of your own modules are believed.
There is no proof, and one benchmark: AgentDojo, with one model and one attack. A review
found serious problems within a day of the first release (advisory GHSA-9476-pw48-2w23, High); 0.1.3 fixes them. My own trial of 0.2.0 found one more (`fetch` followed a redirect to
another server and the answer counted as public; advisory GHSA-mhcc-p2rc-95cg,
Moderate); 0.2.0 fixes it. Every version before 0.2.0 is yanked on PyPI.

**Review.** The review that found the problems was not an independent audit: it was my
own review. No independent security audit has been done.

```bash
pip install portun
portun init my-agent        # a small mail agent, with tests
cd my-agent
portun check                # no errors
portun run main.portun      # replies to contacts only; the mailbox is a demo
```

Source: https://github.com/vahapogut/portun (Apache License 2.0)

## X

A thread. Each post is within 280 characters.

1/ Prompt injection is SQL injection again: instructions and data share one channel. The fix
that lasted for SQL was a structure, not a filter. Portun tries the same for AI agents: a
Python-like language whose checker refuses the unsafe program.

2/ Every value is labelled trusted or untrusted. A model has no tools, and its answer is as
untrusted as what it read. An untrusted value cannot be a recipient, a URL, a path or a
command. The checker says so before the program runs, with the path the data took.

3/ It builds on CaMeL and FIDES, which follow labels while the agent runs. Portun checks
before the run, on a program a developer wrote, and again at run time.

4/ Limits: alpha. The plan is code written ahead of time. The declarations of your own
modules are believed. No proof; one benchmark. A review found serious problems on day one
(GHSA-9476-pw48-2w23, High); 0.1.3 fixes them. One more since (redirects in fetch, GHSA-mhcc-p2rc-95cg); fixed in 0.2.0, older versions yanked.

5/ The review was not an independent audit: it was my own review. No independent security
audit has been done.

6/ pip install portun, then portun init my-agent. No key needed.
https://github.com/vahapogut/portun

## LinkedIn

Teams keep AI agents read-only for a simple reason: nobody can promise that a sentence in an
email will not decide who the agent writes to.

Portun is an open-source attempt to make that a property of the program. It is a small
language with Python's syntax. Every value carries a label that says where it came from, and
a checker refuses a program in which text from a stranger could choose a recipient, a URL, a
path or a command. The model is assumed to be fooled; what it answers cannot steer a
sensitive action. Every exception (a match against a trusted list, a person's approval) is
visible in the code and written to an audit log.

It builds on research: CaMeL (Debenedetti et al.) and FIDES (Costa et al., Microsoft). They
track where data came from while the agent runs; Portun checks before the program runs and
again while it does.

The limits, plainly. It is alpha. The plan of the agent is code written ahead of time, so
an agent where the model picks its next tool does not fit yet. The declarations of your own
modules are believed. There is no formal proof, and one benchmark: AgentDojo, with one model
and one attack. And a review found serious problems within a day of the first release: the advisory is GHSA-9476-pw48-2w23, rated High,
and version 0.1.3 fixes them. My own trial of 0.2.0 found one more, a redirect that
`fetch` followed to another server (advisory GHSA-mhcc-p2rc-95cg, rated Moderate), and 0.2.0
fixes it. Every version before 0.2.0 is yanked on PyPI.

The review that found the problems was not an independent audit: it was my own review.
No independent security audit has been done.

If you build agents that act on what they read, I would value your view on where this model
of trust breaks: https://github.com/vahapogut/portun
