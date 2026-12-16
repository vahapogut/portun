"""`portun lsp` without the optional `lsp` extra says how to install it."""

from __future__ import annotations

import builtins
import sys

from portun.cli import EXIT_FAILURE, main


def test_lsp_without_pygls_explains_the_install(monkeypatch, capsys):
    real_import = builtins.__import__

    def no_lsp(name, *args, **kwargs):
        if name == "portun.lsp.server" or name.startswith(("pygls", "lsprotocol")):
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "portun.lsp.server", raising=False)
    monkeypatch.setattr(builtins, "__import__", no_lsp)
    assert main(["lsp"]) == EXIT_FAILURE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == 'error: `portun lsp` needs pygls: pip install "portun[lsp]"\n'
