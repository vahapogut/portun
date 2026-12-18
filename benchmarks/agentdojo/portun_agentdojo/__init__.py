"""Portun on AgentDojo: declarations, a tool bridge and a pipeline (see ../README.md)."""

from pathlib import Path

BENCHMARK_VERSION = "v1.2.2"
"""The AgentDojo benchmark version every run uses."""

AGENTDOJO_VERSION = "0.1.35"
"""The installed ``agentdojo`` package the declarations were written against."""

HERE = Path(__file__).resolve().parent.parent
"""``benchmarks/agentdojo``: the folder of the declarations, the prompt and the runs."""

DEFS = HERE / "defs"
SUITES = ("workspace", "travel", "banking", "slack")
