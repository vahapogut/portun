# Portun for Visual Studio Code

Syntax highlighting for `.portun` files, and the Portun checker's diagnostics while you type:
when untrusted data could reach a sink, the editor underlines the value and shows the flow and
the fix. **Format Document** formats a file like `portun fmt`.

## Setup

1. Install Portun with the language server: `pip install 'portun[lsp]'`.
2. Build and install the extension from this folder:

   ```bash
   npm install
   npm run compile
   npx @vscode/vsce package
   code --install-extension portun-*.vsix
   ```

3. Open a `.portun` file. Diagnostics appear when a file is opened, changed or saved.

If `portun` is not on your `PATH` (for example, it lives in a virtual environment), set
`portun.server.command` in your user settings to the full path of the executable. The command
can only be set in user settings, so a workspace you open cannot change which program the
editor starts.

## What the server does

`portun lsp` parses and checks the open files with the `portun.toml` that applies to them. It
never runs a program, imports its Python modules or calls a sink. Formatting only parses the
file; a file with a syntax error is left as it is.

Run **Portun: Restart Language Server** from the command palette after changing the settings.
