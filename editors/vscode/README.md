# Portun for Visual Studio Code

Syntax highlighting for `.portun` files, and the Portun checker's diagnostics while you type:
when untrusted data could reach a sink, the editor underlines the value and shows the flow and
the fix. **Format Document** formats a file like `portun fmt`.

## Setup

Install Portun with its language server (Python 3.11 or newer), then this extension:

```bash
pip install "portun[lsp]"
code --install-extension vahapogut1.portun
```

You can also find the extension by searching for **Portun** in the Extensions view. Open a
`.portun` file: diagnostics appear when a file is opened, changed or saved.

If `portun` is not on your `PATH` (for example, it lives in a virtual environment), set
`portun.server.command` in your user settings to the full path of the executable, such as
`C:\path\to\.venv\Scripts\portun.exe` on Windows or `/path/to/.venv/bin/portun` elsewhere. The
command can only be set in user settings, so a workspace you open cannot change which program
the editor starts. Run **Portun: Restart Language Server** from the command palette after
changing it.

## What the server does

`portun lsp` parses and checks the open files with the `portun.toml` that applies to them. It
never runs a program, imports its Python modules or calls a sink. Formatting only parses the
file; a file with a syntax error is left as it is.

## Learn the language

- [Portun on GitHub](https://github.com/vahapogut/portun): what it protects against, with
  examples.
- [Guide for language models](https://github.com/vahapogut/portun/blob/main/docs/llm-guide.md):
  the whole language in one file.
- [Error codes](https://github.com/vahapogut/portun/tree/main/docs/errors), also shown by
  `portun explain <code>`.
- [Report a problem](https://github.com/vahapogut/portun/issues), or a
  [security issue](https://github.com/vahapogut/portun/security/policy) privately.

## Building from source

From a clone of the repository, in `editors/vscode`:

```bash
npm install
npm run compile
npx @vscode/vsce package
code --install-extension portun-*.vsix
```

### Diagnostics in 0.11.0

The 0.11.0 language server tracks record fields and reports `E226` for model
extraction into records that contain trusted fields.

### Diagnostics in 0.10.0

Use the 0.10.0 language server to see invalid tool budgets (`E225`) and
declarations outside operator policy (`S026`) before running a program.

### Diagnostics in 0.9.0

Use the 0.9.0 language server to check private approvals and explicit publication
(E224, S002, S025, R323).

### Diagnostics in 0.8.0

The grammar highlights `human.choose`. Use the 0.8.0 language server for menu diagnostics
and the runtime for the final argument check.

The editor rechecks after a short pause in typing and watches changes to
`portun.toml`, `.portun`, `.txt` and `.list` files. For another allowlist file
extension, edit or save the open Portun document to refresh its diagnostics.
The server caches validated list contents only for editor checks. Running a
program always loads the lists again.
