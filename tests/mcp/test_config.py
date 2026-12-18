"""``[mcp.<server>]`` in ``portun.toml`` (ADR-0085): names of variables, never their values."""

from __future__ import annotations

import pytest

from portun.config import ConfigError, MCPServerConfig, load_config


def read(tmp_path, text: str):
    path = tmp_path / "portun.toml"
    path.write_text(text, encoding="utf-8")
    return load_config(path)


def test_a_server_has_a_command_arguments_environment_names_and_a_timeout(tmp_path):
    config = read(
        tmp_path,
        '[mcp.files]\ncommand = "npx"\nargs = ["-y", "files-server"]\n'
        'env = ["FILES_TOKEN"]\ntimeout = 30\n\n[mcp.notes-2]\ncommand = "notes"\n',
    )
    assert config.mcp == {
        "files": MCPServerConfig("npx", ("-y", "files-server"), ("FILES_TOKEN",), 30),
        "notes-2": MCPServerConfig("notes", (), (), 60),
    }


def test_without_a_table_there_are_no_servers(tmp_path):
    assert read(tmp_path, '[project]\nname = "x"\n').mcp == {}


CASES = [
    ("mcp = 3\n", "[mcp] must be a table of servers, such as [mcp.files]"),
    ('[mcp]\ncommand = "x"\n', "[mcp] command: each server is a section, such as [mcp.command]"),
    (
        '[mcp."two words"]\ncommand = "x"\n',
        "[mcp] 'two words' is not a valid server name: use letters, digits, '_' and '-', starting with a letter",
    ),
    ('[mcp.files]\ncommand = "x"\nurl = "http://x"\n', "unknown key 'url' in [mcp.files]"),
    ("[mcp.files]\nargs = []\n", "[mcp.files] needs a command"),
    ('[mcp.files]\ncommand = ""\n', "[mcp.files] needs a command"),
    ("[mcp.files]\ncommand = 1\n", "[mcp.files] command must be a string"),
    ('[mcp.files]\ncommand = "x"\nargs = "a b"\n', "[mcp.files] args must be a list of strings"),
    ('[mcp.files]\ncommand = "x"\nenv = "TOKEN"\n', "[mcp.files] env must be a list of strings"),
    (
        '[mcp.files]\ncommand = "x"\ntimeout = 0\n',
        "[mcp.files] timeout must be a whole number of seconds from 1 to 600",
    ),
    (
        '[mcp.files]\ncommand = "x"\ntimeout = 601\n',
        "[mcp.files] timeout must be a whole number of seconds from 1 to 600",
    ),
    (
        '[mcp.files]\ncommand = "x"\ntimeout = 1.5\n',
        "[mcp.files] timeout must be a whole number of seconds from 1 to 600",
    ),
    (
        '[mcp.files]\ncommand = "x"\ntimeout = true\n',
        "[mcp.files] timeout must be a whole number of seconds from 1 to 600",
    ),
    (
        '[mcp.files]\ncommand = "x"\nenv = ["9TOKEN"]\n',
        "[mcp.files] env: item 1 is not the name of an environment variable",
    ),
]


@pytest.mark.parametrize(("text", "message"), CASES)
def test_invalid_server_tables_are_errors(tmp_path, text, message):
    with pytest.raises(ConfigError) as error:
        read(tmp_path, text)
    assert str(error.value) == f"{tmp_path.as_posix()}/portun.toml: {message}"


def test_a_value_in_env_is_refused_without_repeating_it(tmp_path):
    """A key pasted into the file must not be echoed into a terminal or a CI log."""
    pasted = "sk-test-1234567890"
    with pytest.raises(ConfigError) as error:
        read(tmp_path, f'[mcp.files]\ncommand = "x"\nenv = ["FILES_TOKEN={pasted}"]\n')
    message = str(error.value)
    assert message.endswith(
        "[mcp.files] env holds names of environment variables, not values: "
        "write FILES_TOKEN and set it in the environment"
    )
    assert pasted not in message


def test_an_invalid_env_item_is_not_repeated_either(tmp_path):
    pasted = "sk-test-abc.def"
    with pytest.raises(ConfigError) as error:
        read(tmp_path, f'[mcp.files]\ncommand = "x"\nenv = ["OK", "{pasted}"]\n')
    assert str(error.value).endswith(
        "[mcp.files] env: item 2 is not the name of an environment variable"
    )
    assert pasted not in str(error.value)
