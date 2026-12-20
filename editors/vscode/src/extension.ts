// The Portun extension: starts `portun lsp` and shows the checker's diagnostics.
//
// The server only parses and checks the open files; it never runs a program. Its command comes
// from user settings only ("scope": "machine" in package.json), so a workspace cannot make the
// editor start a different executable.

import * as vscode from "vscode";
import { LanguageClient, LanguageClientOptions, ServerOptions } from "vscode-languageclient/node";

let client: LanguageClient | undefined;

export async function activate(context: vscode.ExtensionContext): Promise<void> {
  const dependencies = vscode.workspace.createFileSystemWatcher(
    "**/{portun.toml,*.portun,*.txt,*.list}",
  );
  context.subscriptions.push(
    dependencies,
    vscode.commands.registerCommand("portun.restartServer", async () => {
      await stopServer();
      await startServer(dependencies);
    }),
  );
  await startServer(dependencies);
}

export async function deactivate(): Promise<void> {
  await stopServer();
}

async function startServer(dependencies: vscode.FileSystemWatcher): Promise<void> {
  const settings = vscode.workspace.getConfiguration("portun");
  const command = settings.get<string>("server.command", "portun");
  const args = settings.get<string[]>("server.args", ["lsp"]);
  // stdio is the default transport. Naming it in a `transport` option would make the client
  // append `--stdio` to the arguments.
  const serverOptions: ServerOptions = { command, args };
  const clientOptions: LanguageClientOptions = {
    synchronize: { fileEvents: dependencies },
    documentSelector: [{ scheme: "file", language: "portun" }],
  };
  client = new LanguageClient("portun", "Portun", serverOptions, clientOptions);
  try {
    await client.start();
  } catch (error) {
    client = undefined;
    const message = error instanceof Error ? error.message : String(error);
    void vscode.window.showErrorMessage(
      `Portun: cannot start \`${command} ${args.join(" ")}\` (${message}). ` +
        'Install it with `pip install "portun[lsp]"` or set `portun.server.command`.',
    );
  }
}

async function stopServer(): Promise<void> {
  if (client !== undefined) {
    const running = client;
    client = undefined;
    await running.stop();
  }
}
