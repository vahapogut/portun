"""Demo Python modules used by Portun's examples and tests (ADR-0003).

* :mod:`portun_demo.mail`: an in-memory mailbox loaded from a JSON fixture;
* :mod:`portun_demo.issues`: a fake issue tracker.

They never touch the network, and they only read their own fixture files.
"""
