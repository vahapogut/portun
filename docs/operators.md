# Operating a Portun agent

Start with one read-only tool and credentials that cannot write. Put the following
`portun.toml` beside the entry point. Make the deployment directory and configuration
read-only to the agent and the program author. Pin the entry point, Python modules,
MCP servers and declarations. Portun loads the nearest configuration, so prevent a
nested project from shadowing it. Protect the audit directory separately.

```toml
[policy]
allowed_sinks = []
allowed_tools = ["status"]

[limits]
max_sink_calls = 0
max_llm_calls = 2
max_steps = 100

[budgets.status]
calls = 3
failures = 2
```

Check the actual entry point with `portun check`. The first line should show both
lists and the limits. An unused write declaration also fails. Give the planner a
tools file containing only reviewed declarations. A read-only declaration is a
claim about an implementation. Verify it with server-side permissions.

## Allowing a payment

For a separate deployment that declares only an external `pay` tool, require
approval on its sink and declare `cents: trusted[int]`. The operator can restrict
it to two attempts and 5,000 cents in total.

```toml
[policy]
allowed_sinks = ["external"]
allowed_tools = ["pay"]

[limits]
max_sink_calls = 2
max_llm_calls = 3
max_steps = 200

[budgets.pay]
calls = 2
sum = "cents"
max = 5000
failures = 1
```

After a payment of 3,000 cents, a request for 2,001 stops before the approval
question. A request for 2,000 still fits. Inspect the `operator` event, `reason`
and `counters` in the protected audit log. Totals are exact rational strings.
Earlier operations are not rolled back. Use the remote name for MCP, even when
`@tool` gives a local function a different spelling. Matching names share a cap.

## Failure responses

A returned `False`, a record or dictionary with `ok` or `success` equal to false,
or a truthy `error` field counts as one failure. A successful response from that
tool resets its streak. Adapt other conventions in the reviewed tool wrapper.
An exception or protocol fault still stops immediately. A successful transport
can carry an application failure. Reconcile with the server before restarting.

## Deployment boundaries

Counters reset on each execution. Enforce cross-run quotas, idempotency, ownership
and recipient checks at the service. Limit CPU, memory, time, network egress and
credentials outside Portun. Require MFA for administration and test backup recovery.
A permitted operation can still be the wrong one. See the [threat model](threat-model.md).

## Reviewing Python effects

`allowed_sinks = []` blocks declared sinks. Python externs without a sink
can read files and `@read_only` can also access the network. Restrict tools,
credentials, filesystem access and outbound traffic separately. Verify that
each query keeps private inputs at its intended service.

The audit file records `@read_only` decisions as `read`. Python result events
list observed `effects` (`files`, `network`, `process`), including the attempted
effect on a `blocked` result with `S027`. An empty list says only that no classified
effect was observed. No entry lists what a background thread does between calls or
what Python's garbage collector cleans up during one.
Check for earlier changes before retrying. Portun cannot undo them. See
[limitations](python-bridge.md#observed-extern-effects).
