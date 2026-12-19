# Show HN (draft)

Not posted. Post it yourself; see [the checklist](checklist.md).

Title: Show HN: Portun – a language where prompt injection is a compile-time error

Alternative titles, also within 80 characters:

- Show HN: Portun – a Python-like language that tracks where agent data came from
- Show HN: Portun – untrusted text cannot choose what an AI agent does

URL: https://github.com/vahapogut/portun

## First comment

Hi HN. Portun is a small Python-like language for the part of an AI agent that reads text
from strangers (email, web pages, issues) and then does something (sends mail, calls a URL,
runs a command).

The idea is old and not mine: treat prompt injection as a data-flow problem, the way
prepared statements treated SQL injection. Every value carries a label (trusted or
untrusted, public or private). Functions with side effects declare what they accept. The
program is the plan; a model is called like a function, gets no tools, and its answer is as
untrusted as what it read. A static checker refuses a program in which untrusted data could
choose a recipient, a URL, a path, a command, or whether a sink is called at all. The
runtime enforces the same rules again.

So this agent, which mails whoever the model says an email came from, does not run:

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

To try it, with no account and no API key:

```bash
pip install portun
portun init my-agent        # a small mail agent, with tests
cd my-agent
portun check                # no errors
portun run main.portun      # replies to contacts only; the mailbox is a demo
```

What it builds on. CaMeL (Debenedetti et al.) showed that the structural approach works: a
privileged model writes a program, an interpreter tracks where values came from and checks
policies before each tool call. FIDES (Costa et al., Microsoft) formalizes
information-flow labels for agents and is an experimental middleware feature of Microsoft
Agent Framework.
Both follow labels while the agent runs. Portun checks the same kind of rule before the
program runs, on a program a developer wrote, and then again at runtime. It is not the first
to refuse an unsafe agent program before it runs; docs/why.md in the repository goes
through the closer work (Language-Based Agent Control, the LLMbda calculus) and what each
has that Portun lacks.

What you should know before you trust it:

- It is alpha, and one person maintains it.
- A review found serious problems within a day of the first release: faults in the checker
  that let untrusted data choose a destination, and shipped definitions that labelled file
  contents and command output as trusted. The advisory is GHSA-9476-pw48-2w23, severity
  High. 0.1.3 fixes them. My own trial of 0.2.0 before
  its release found one more: `fetch` followed a redirect to another server, and the
  answer counted as public (advisory GHSA-mhcc-p2rc-95cg, severity Moderate). 0.2.0 fixes
  that, and every version before 0.2.0 is yanked on PyPI. I expect more findings.
- That review was not an independent audit: it was my own review. No independent security
  audit has been done.
- The plan is code written ahead of time. An agent where the model decides at run time which
  tool to call next does not fit yet.
- The declarations of your own Python modules are believed. If you declare a function that
  reads the web as trusted, Portun believes you.
- There is no formal proof. The evidence is a test suite (thirteen attack scenarios in
  which the model obeys the attacker in every answer, and programs that must be rejected or
  accepted) and one benchmark, AgentDojo, with one model and one attack:
  https://github.com/vahapogut/portun/blob/main/docs/agentdojo/results.md
- It does not stop a model from being fooled. It limits what a fooled model can cause.
- It stops at the sink. The same review showed that a model could put a Markdown image into
  the research agent's saved notes, with the notes in its address; a viewer that loads
  remote images would have sent them. The agent now breaks such markup before it writes
  (`defuse`, shipped since 0.3.0), so nothing loads by itself. The addresses stay as text and a viewer may show them as
  clickable. The threat model names the limit.

The repository also has a research agent written in it, and a log of everything that got
in the way (docs/friction-log.md). The log is not flattering: matching the items of an
untrusted list against an allow list is awkward, and one run with a real model found a bug
in the agent that every scripted test had passed.

I would like to hear where the model of trust is wrong, and what an agent you have built
would need that this cannot express.

- Repository: https://github.com/vahapogut/portun
- Advisory: https://github.com/vahapogut/portun/security/advisories/GHSA-9476-pw48-2w23
- Advisory: https://github.com/vahapogut/portun/security/advisories/GHSA-mhcc-p2rc-95cg
- CaMeL: https://arxiv.org/abs/2503.18813
- FIDES: https://arxiv.org/abs/2505.23643
