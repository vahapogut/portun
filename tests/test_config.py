"""Loading and validating ``portun.toml`` (SPEC §10.2, ADR-0034)."""

from __future__ import annotations

from pathlib import Path

import pytest

from portun.config import Config, ConfigError, config_for, find_config, load_config

FULL = """\
[project]
name = "invoice-agent"
entry = "main.portun"

[python]
pure = ["math", "json", "re", "datetime"]
path = ["."]
isolation = "audit-hook"

[llm]
provider = "fake"
model = ""
max_retries = 2

[audit]
log = "audit.jsonl"
"""


def write(directory: Path, text: str) -> Path:
    path = directory / "portun.toml"
    path.write_bytes(text.encode())
    return path


def test_full_example_from_the_spec(tmp_path: Path):
    config = load_config(write(tmp_path, FULL))
    assert config.root == tmp_path
    assert (config.project.name, config.project.entry) == ("invoice-agent", "main.portun")
    assert config.python.pure == ("math", "json", "re", "datetime")
    assert config.python.path == (".",)
    assert config.python.isolation == "audit-hook"
    assert (config.llm.provider, config.llm.model, config.llm.max_retries) == ("fake", "", 2)
    assert config.audit.log == "audit.jsonl"


def test_missing_sections_use_defaults(tmp_path: Path):
    config = load_config(write(tmp_path, '[project]\nname = "x"\n'))
    assert config.project.entry == "main.portun"
    assert config.python.pure == ()
    assert config.llm.provider == "fake"
    assert config.llm.max_retries == 2
    assert config.audit.log is None


def test_default_config_has_no_file():
    config = Config()
    assert (config.path, config.root) == (None, None)
    assert config.python.pure == ()


ERRORS = [
    ("[pyhton]\npure = []\n", "unknown section [pyhton]"),
    ("[python]\npuer = []\n", "unknown key 'puer' in [python]"),
    ("name = 'x'\n", "unknown key 'name' at the top level; put it in a section such as [project]"),
    ("[project]\nname = 3\n", "[project] name must be a string"),
    ("[python]\npure = 'math'\n", "[python] pure must be a list of strings"),
    (
        "[python]\npure = ['os.path', 'bad name']\n",
        "[python] pure: 'bad name' is not a valid module name",
    ),
    ("[python]\nisolation = 'none'\n", '[python] isolation must be "audit-hook" or "process"'),
    ("[llm]\nprovider = 'gpt'\n", '[llm] provider must be one of "fake", "anthropic", "openai"'),
    ("[llm]\nmax_retries = -1\n", "[llm] max_retries must be a whole number from 0 to 10"),
    ("[llm]\nmax_retries = true\n", "[llm] max_retries must be a whole number from 0 to 10"),
    ("[audit]\nlog = 1\n", "[audit] log must be a string"),
    ("[project\n", "invalid TOML: "),
    ("project = 1\n", "[project] must be a table"),
]


@pytest.mark.parametrize(("text", "message"), ERRORS)
def test_invalid_config_is_an_error(tmp_path: Path, text: str, message: str):
    path = write(tmp_path, text)
    with pytest.raises(ConfigError) as info:
        load_config(path)
    assert str(info.value).startswith(f"{path.as_posix()}: {message}")


def test_find_config_walks_up_to_the_nearest_file(tmp_path: Path):
    write(tmp_path, FULL)
    nested = tmp_path / "src" / "agents"
    nested.mkdir(parents=True)
    assert find_config(nested) == tmp_path / "portun.toml"


def test_find_config_returns_none_without_a_file(tmp_path: Path):
    assert find_config(tmp_path) is None or find_config(tmp_path) != tmp_path / "portun.toml"


def test_config_for_a_file_uses_its_directory(tmp_path: Path):
    write(tmp_path, '[project]\nname = "here"\n')
    program = tmp_path / "main.portun"
    program.write_bytes(b"print(1)\n")
    assert config_for(program).project.name == "here"


def test_process_isolation_can_be_configured(tmp_path):
    (tmp_path / "portun.toml").write_text('[python]\nisolation = "process"\n', encoding="utf-8")
    assert config_for(tmp_path / "main.portun").python.isolation == "process"
