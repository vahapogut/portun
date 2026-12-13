# Security Policy

Portun exists to guarantee that untrusted data cannot control a sensitive action of an AI agent.
Any way around that guarantee is a vulnerability, and we want to hear about it.

## Supported versions

Portun is pre-release software. Until v0.1.0 is tagged, only the latest commit on `main`
receives security fixes. After that, the latest minor release is supported.

## Reporting a vulnerability privately

**Please do not open a public issue, discussion or pull request for a security problem.**

Use GitHub's private vulnerability reporting instead: open the repository's **Security** tab
and choose **Report a vulnerability**
([how it works](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability)).
Only the maintainers can see the report.

> Maintainers: private vulnerability reporting must be enabled in the repository settings
> before the repository is made public.

A good report contains:

- the Portun version or commit, your Python version and operating system;
- a minimal Portun program (and any `extern` declarations or Python modules it needs);
- the command you ran (`portun check`, `portun run`, ...), what happened and what you expected;
- which security invariant you believe is broken (see the list below), if you know.

## What happens next

These are best-effort targets for a volunteer-run project:

- acknowledgement within **3 business days**;
- an initial assessment within **10 business days**;
- a fix and a coordinated disclosure date agreed with you (at most 90 days by default);
- credit in the advisory and changelog, unless you prefer to stay anonymous.

## What counts as a vulnerability

Anything that breaks one of Portun's security invariants (I1–I9), for example:

- `portun check` accepts a program in which, without a declassifier, an untrusted value reaches
  a `trusted[...]` or `dest[...]` parameter or a `dangerous` sink (I1), a private value reaches
  a `public` sink (I2), or a sink runs under untrusted control flow (I3);
- an LLM call gains access to tools or other side effects (I4);
- a label is lowered without a declassifier, or a declassification is missing from the audit
  log (I5);
- an undeclared Python module can be imported, or pure Python code escapes the pure-call
  window (I6);
- Portun code can catch or suppress `PortunSecurityError`, or the runtime fails open (I7);
- the checker accepts a program that the runtime then blocks, or vice versa, on the example and
  attack suites (I8);
- `portun run` executes a program that has security errors (I9);
- API keys or other secrets appear in logs or audit files.

## Out of scope for v0.1

These are documented limitations, not vulnerabilities. Hardening ideas about
them are still welcome as regular issues:

- malicious Portun source code or malicious `extern` declarations;
- side channels (timing, resource usage) and denial of service;
- attacks on the Python interpreter itself;
- C extensions that bypass Python audit hooks with raw system calls;
- implicit leaks of *private* data through control flow (v0.1 tracks only integrity there);
- a language model being fooled by injected text. Portun assumes the model *will* be fooled;
  it limits what fooled output can do.

## Safe harbor

We will not pursue or support legal action against anyone who researches and reports a
vulnerability in good faith, on systems they own or are authorized to test, and who gives us
reasonable time to fix it before disclosure.
