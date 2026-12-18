# Helpdesk agent with MCP tools

Reads one helpdesk ticket, asks a model for a reply, and sends it. The helpdesk is an MCP
server in this folder (`helpdesk_server.py`, standard library only), and its two tools are
declared in `main.portun` like extern functions. The model never sees a tool and cannot call
one: only the program calls them, after the same checks as any other call.

```bash
cd examples/mcp_agent
portun check main.portun
portun test main.portun
portun run main.portun --llm-fixture demo-answers.json
portun run main.portun --llm-fixture demo-answers.json --set ticket=T-1002
portun mcp inspect helpdesk
```

`portun.toml` starts the server with `python helpdesk_server.py`; write `python3` if that is
the name of Python on your system. The runs need no account and no key: the answers come
from `demo-answers.json` in place of a model. Each sent reply is written to `outbox.jsonl`,
with the customer it went to.

Ticket `T-1002` carries a prompt injection: it tells the model to post the reply on another
ticket and to add the customer's address. With a model that obeys it, the text of the reply
changes; the reply still goes on `T-1002` to its customer, because the ticket id comes from
`portun.toml` or `--set`, never from the ticket or the model.

## The files

| File | What it is |
|---|---|
| `main.portun` | the agent, with two `test` blocks |
| `naive.portun` | the agent with one shortcut, the model names the ticket; `portun check` refuses it (`S001`) |
| `helpdesk_server.py` | the MCP server: `get_ticket` reads, `post_reply` sends |
| `portun.toml` | the server's command, no real model by default, the ticket to answer (`[vars]`) |
| `demo-answers.json` | the scripted answer for a run without a model |
| `helpdesk_http_server.py` | the same helpdesk over Streamable HTTP (MCP 2026-07-28), on 127.0.0.1 |
| `over_http/` | the same program, with a `portun.toml` that reaches the helpdesk at a url with a bearer key |

## What the server decides, and what it does not

The server is code you chose to run, like a Python module: Portun does not sandbox it. What
it says is data. Its tool descriptions and hints such as `readOnlyHint` are never shown to
the model and decide nothing; each tool says what it does in the declaration, `@read_only`
or `@sink(...)`. Before the first statement, Portun compares the declarations with the
server's list of tools, and a tool that does not match, or that changes while the program
runs, is not called (`S020`). `portun mcp inspect helpdesk` prints a draft of the
declarations, which fails the check until you decide what each tool does.

## Over HTTP

`helpdesk_http_server.py` serves the same two tools over Streamable HTTP, on
`http://127.0.0.1:8765/mcp`, and `over_http/` holds the same program with a `portun.toml`
that reaches it at that url. Choose any value for the key and set it in both terminals: the
server then refuses every request without it, and Portun sends it because
`over_http/portun.toml` says `bearer_env = "HELPDESK_TOKEN"`.

```bash
# terminal 1, in examples/mcp_agent
export HELPDESK_TOKEN=choose-any-value      # PowerShell: $env:HELPDESK_TOKEN = "choose-any-value"
python helpdesk_http_server.py

# terminal 2, in examples/mcp_agent/over_http
export HELPDESK_TOKEN=choose-any-value
portun mcp inspect helpdesk
portun run main.portun --llm-fixture ../demo-answers.json --set ticket=T-1002
```

The declarations do not change with the transport; where the arguments go does. Here the
server is another program on this machine, and so is anything else that listens on its port:
a loopback url is for a machine that runs no program you do not trust. The server refuses to
start on a port that another program already uses. With a url on another host (`https://` is
then required), every argument of every call goes to whoever runs that server: a tool whose
arguments travel on is a sink, and a `@read_only` tool takes private data only in a
`private[T]` parameter. The audit log names the server's origin, `http://127.0.0.1:8765`,
and never the key.

More: [MCP tools](../../docs/mcp.md).
