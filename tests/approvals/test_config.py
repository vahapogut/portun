"""``[approvals]`` in ``portun.toml`` (ADR-0089): the command that answers approval requests."""

from __future__ import annotations

import pytest

from portun.config import ApprovalsConfig, ConfigError, load_config


def read(tmp_path, text: str):
    path = tmp_path / "portun.toml"
    path.write_text(text, encoding="utf-8")
    return load_config(path)


def test_the_section_has_a_command_arguments_environment_names_and_a_timeout(tmp_path):
    config = read(
        tmp_path,
        '[approvals]\ncommand = "python"\nargs = ["approver/queue.py", "queue"]\n'
        'env = ["PUSH_TOKEN"]\ntimeout = 900\n',
    )
    assert config.approvals == ApprovalsConfig(
        "python", ("approver/queue.py", "queue"), ("PUSH_TOKEN",), 900
    )


def test_only_the_command_is_needed(tmp_path):
    config = read(tmp_path, '[approvals]\ncommand = "approve"\n')
    assert config.approvals == ApprovalsConfig("approve", (), (), 300)


def test_without_the_section_there_is_no_approval_command(tmp_path):
    assert read(tmp_path, '[project]\nname = "x"\n').approvals is None


@pytest.mark.parametrize("seconds", [1, 86400])
def test_the_timeout_may_be_one_second_to_a_day(tmp_path, seconds):
    config = read(tmp_path, f'[approvals]\ncommand = "x"\ntimeout = {seconds}\n')
    assert config.approvals is not None
    assert config.approvals.timeout == seconds


TIMEOUT = "[approvals] timeout must be a whole number of seconds from 1 to 86400"
CASES = [
    ("approvals = 3\n", "[approvals] must be a table"),
    ("[approvals]\nargs = []\n", "[approvals] needs a command"),
    ('[approvals]\ncommand = ""\n', "[approvals] needs a command"),
    ("[approvals]\ncommand = 1\n", "[approvals] command must be a string"),
    ('[approvals]\ncommand = "x"\nurl = "https://x.example"\n', "unknown key 'url' in [approvals]"),
    ('[approvals]\ncommand = "x"\nargs = "a b"\n', "[approvals] args must be a list of strings"),
    ('[approvals]\ncommand = "x"\nenv = "TOKEN"\n', "[approvals] env must be a list of strings"),
    (
        '[approvals]\ncommand = "x"\nenv = ["A", "9B"]\n',
        "[approvals] env: item 2 is not the name of an environment variable",
    ),
    ('[approvals]\ncommand = "x"\ntimeout = 0\n', TIMEOUT),
    ('[approvals]\ncommand = "x"\ntimeout = 86401\n', TIMEOUT),
    ('[approvals]\ncommand = "x"\ntimeout = 1.5\n', TIMEOUT),
    ('[approvals]\ncommand = "x"\ntimeout = true\n', TIMEOUT),
    ('[approvals]\ncommand = "x"\ntimeout = "300"\n', TIMEOUT),
]


@pytest.mark.parametrize(("text", "message"), CASES)
def test_invalid_approval_sections_are_errors(tmp_path, text, message):
    with pytest.raises(ConfigError) as error:
        read(tmp_path, text)
    assert str(error.value) == f"{tmp_path.as_posix()}/portun.toml: {message}"


def test_a_value_in_env_is_refused_without_repeating_it(tmp_path):
    """A key pasted into the file must not be echoed into a terminal or a CI log."""
    pasted = "sk-test-1234567890"
    with pytest.raises(ConfigError) as error:
        read(tmp_path, f'[approvals]\ncommand = "x"\nenv = ["PUSH_TOKEN={pasted}"]\n')
    message = str(error.value)
    assert message == (
        f"{tmp_path.as_posix()}/portun.toml: [approvals] env holds names of environment "
        "variables, not values: write PUSH_TOKEN and set it in the environment"
    )
    assert pasted not in message
