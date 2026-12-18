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
    (
        '[mcp.files]\ncommand = "x"\nurl = "https://x.example/mcp"\n',
        "[mcp.files] has both a command and a url; give one of them",
    ),
    ("[mcp.files]\nargs = []\n", "[mcp.files] needs a command or a url"),
    ('[mcp.files]\ncommand = ""\n', "[mcp.files] needs a command or a url"),
    ('[mcp.files]\ncommand = "x"\ncookie = "y"\n', "unknown key 'cookie' in [mcp.files]"),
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


# ---------------------------------------------------------------------- servers at a url (ADR-0087)


def test_a_server_at_a_url_has_a_url_a_key_variable_and_a_timeout(tmp_path):
    config = read(
        tmp_path,
        '[mcp.wiki]\nurl = "https://mcp.example.com/mcp"\nbearer_env = "WIKI_TOKEN"\n'
        'timeout = 20\n\n[mcp.local]\nurl = "http://127.0.0.1:8765/mcp"\n',
    )
    assert config.mcp == {
        "wiki": MCPServerConfig(
            url="https://mcp.example.com/mcp", bearer_env="WIKI_TOKEN", timeout=20
        ),
        "local": MCPServerConfig(url="http://127.0.0.1:8765/mcp"),
    }
    assert config.warnings == ()


@pytest.mark.parametrize(
    ("url", "origin"),
    [
        ("https://mcp.example.com/mcp", "https://mcp.example.com:443"),
        ("https://MCP.Example.com:8443", "https://mcp.example.com:8443"),
        ("http://127.0.0.1:8765/mcp", "http://127.0.0.1:8765"),
        ("http://localhost/mcp", "http://localhost:80"),
        ("http://[::1]:9000/mcp", "http://[::1]:9000"),
        ("HTTPS://10.0.0.5/a/b?c=d", "https://10.0.0.5:443"),
    ],
)
def test_the_origin_of_a_url_is_its_scheme_host_and_port(url, origin):
    assert MCPServerConfig(url=url).origin == origin


def test_a_server_started_by_a_command_has_no_origin():
    assert MCPServerConfig("npx").origin is None


URL_CASES = [
    ("url = 3", "[mcp.wiki] url must be a string"),
    ('url = ""', "[mcp.wiki] needs a command or a url"),
    ('url = "ftp://mcp.example.com/mcp"', "[mcp.wiki] url must start with https://"),
    ('url = "mcp.example.com/mcp"', "[mcp.wiki] url must start with https://"),
    (
        'url = "http://mcp.example.com/mcp"',
        "[mcp.wiki] url uses http:// for a host other than 127.0.0.1, ::1 or localhost; "
        "use https://",
    ),
    (
        'url = "http://127.0.0.2:8000/mcp"',
        "[mcp.wiki] url uses http:// for a host other than 127.0.0.1, ::1 or localhost; "
        "use https://",
    ),
    (
        'url = "http://0.0.0.0:8000/mcp"',
        "[mcp.wiki] url uses http:// for a host other than 127.0.0.1, ::1 or localhost; "
        "use https://",
    ),
    (
        'url = "http://localhost.evil.example/mcp"',
        "[mcp.wiki] url uses http:// for a host other than 127.0.0.1, ::1 or localhost; "
        "use https://",
    ),
    (
        'url = "https://mcp.example.com/my docs"',
        "[mcp.wiki] url may hold only visible ASCII characters, without spaces",
    ),
    (
        'url = "https://mcp.example.com/\\r\\nX-Evil: 1"',
        "[mcp.wiki] url may hold only visible ASCII characters, without spaces",
    ),
    (
        'url = "https://mcp.exämple.com/mcp"',
        "[mcp.wiki] url may hold only visible ASCII characters, without spaces",
    ),
    ('url = "https:///mcp"', "[mcp.wiki] url has no host"),
    ('url = "https://:443/mcp"', "[mcp.wiki] url has no host"),
    ('url = "https://mcp_.example.com!/mcp"', "[mcp.wiki] url has an invalid host"),
    ('url = "https://[::zz]/mcp"', "[mcp.wiki] url has an invalid host"),
    ('url = "https://[::1]x/mcp"', "[mcp.wiki] url has an invalid host"),
    ('url = "http://[fe80::1%25eth0]/mcp"', "[mcp.wiki] url has an invalid host"),
    ('url = "https://[::1/mcp"', "[mcp.wiki] url has an invalid host"),
    ('url = "https://mcp.example.com:99999/mcp"', "[mcp.wiki] url has an invalid port"),
    ('url = "https://mcp.example.com:0/mcp"', "[mcp.wiki] url has an invalid port"),
    ('url = "https://mcp.example.com:x/mcp"', "[mcp.wiki] url has an invalid port"),
    (
        'url = "https://mcp.example.com/mcp#tools"',
        "[mcp.wiki] url has a fragment (#...), which is never sent to a server",
    ),
    (
        'url = "https://mcp.example.com"\nargs = ["-y"]',
        "[mcp.wiki] args is for a server started by a command, not for one at a url",
    ),
    (
        'url = "https://mcp.example.com"\nenv = ["TOKEN"]',
        "[mcp.wiki] env is for a server started by a command, not for one at a url",
    ),
    (
        'command = "wiki-server"\nbearer_env = "TOKEN"',
        "[mcp.wiki] bearer_env is for a server at a url; a server started by a command gets "
        "its key through env",
    ),
    ('url = "https://mcp.example.com"\nbearer_env = 7', "[mcp.wiki] bearer_env must be a string"),
    (
        'url = "https://mcp.example.com"\nbearer_env = ""',
        "[mcp.wiki] bearer_env is not the name of an environment variable",
    ),
    (
        'url = "https://mcp.example.com"\nbearer_env = "9TOKEN"',
        "[mcp.wiki] bearer_env is not the name of an environment variable",
    ),
]


@pytest.mark.parametrize(("body", "message"), URL_CASES)
def test_invalid_url_servers_are_errors(tmp_path, body, message):
    with pytest.raises(ConfigError) as error:
        read(tmp_path, f"[mcp.wiki]\n{body}\n")
    assert str(error.value) == f"{tmp_path.as_posix()}/portun.toml: {message}"


@pytest.mark.parametrize(
    "url",
    [
        "https://alice:s3cret-pass@mcp.example.com/mcp",
        "https://s3cret-pass@mcp.example.com/mcp",
        "http://alice:s3cret-pass@127.0.0.1:8000/mcp",
    ],
)
def test_a_user_name_or_password_in_the_url_is_refused_without_repeating_it(tmp_path, url):
    with pytest.raises(ConfigError) as error:
        read(tmp_path, f'[mcp.wiki]\nurl = "{url}"\n')
    message = str(error.value)
    assert message.endswith(
        "[mcp.wiki] url holds a user name or password; give a key with bearer_env instead"
    )
    assert "s3cret-pass" not in message
    assert "alice" not in message


def test_a_key_pasted_into_bearer_env_is_not_repeated(tmp_path):
    pasted = "ghp-abc.def/123"
    with pytest.raises(ConfigError) as error:
        read(tmp_path, f'[mcp.wiki]\nurl = "https://mcp.example.com"\nbearer_env = "{pasted}"\n')
    assert str(error.value).endswith(
        "[mcp.wiki] bearer_env is not the name of an environment variable"
    )
    assert pasted not in str(error.value)


def test_a_query_in_the_url_is_a_warning_that_does_not_repeat_it(tmp_path):
    config = read(tmp_path, '[mcp.wiki]\nurl = "https://mcp.example.com/mcp?api_key=sk-live-123"\n')
    assert config.mcp["wiki"].url == "https://mcp.example.com/mcp?api_key=sk-live-123"
    assert config.warnings == (
        f"{tmp_path.as_posix()}/portun.toml: [mcp.wiki] url has a query (?...); a key belongs "
        "in a header (bearer_env), not in the address",
    )
    assert "sk-live-123" not in config.warnings[0]


@pytest.mark.parametrize(
    "url",
    [
        "https://mcp.example.com",
        "https://mcp.example.com:8443/v1/mcp",
        "https://10.1.2.3/mcp",
        "https://[2001:db8::1]:8443/mcp",
        "http://127.0.0.1:8765/mcp",
        "http://[::1]/mcp",
        "http://localhost:3000/mcp",
        "http://LocalHost:3000/mcp",
        "https://mcp-1.internal_net.example/mcp",
    ],
)
def test_valid_urls_are_accepted(tmp_path, url):
    assert read(tmp_path, f'[mcp.wiki]\nurl = "{url}"\n').mcp["wiki"].url == url
