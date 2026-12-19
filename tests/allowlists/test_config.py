"""``[allowlists]`` in ``portun.toml`` (ADR-0090): names for list files of the project."""

from __future__ import annotations

import pytest

from portun.allowlists import load
from portun.config import ConfigError, load_config


def read(tmp_path, text: str):
    path = tmp_path / "portun.toml"
    path.write_text(text, encoding="utf-8")
    return load_config(path)


def test_each_name_is_a_path_relative_to_portun_toml(tmp_path):
    config = read(
        tmp_path, '[allowlists]\npayees = "allow/payees.txt"\ncontacts = "contacts.txt"\n'
    )
    assert config.allowlists == {"payees": "allow/payees.txt", "contacts": "contacts.txt"}


def test_without_the_section_there_are_no_lists(tmp_path):
    assert read(tmp_path, '[project]\nname = "x"\n').allowlists == {}


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("allowlists = 3\n", "[allowlists] must be a table"),
        ('[allowlists]\n"two words" = "a.txt"\n', "[allowlists] 'two words' is not a valid name"),
        (
            "[allowlists]\npayees = 3\n",
            "[allowlists] payees must be the path of a file, relative to portun.toml",
        ),
        (
            '[allowlists]\npayees = ""\n',
            "[allowlists] payees must be the path of a file, relative to portun.toml",
        ),
        (
            '[allowlists]\npayees = "/etc/payees.txt"\n',
            "[allowlists] payees must stay inside the folder of portun.toml: "
            "no absolute path and no '..'",
        ),
        (
            "[allowlists]\npayees = 'C:\\lists\\payees.txt'\n",
            "[allowlists] payees must stay inside the folder of portun.toml: "
            "no absolute path and no '..'",
        ),
        (
            '[allowlists]\npayees = "../shared/payees.txt"\n',
            "[allowlists] payees must stay inside the folder of portun.toml: "
            "no absolute path and no '..'",
        ),
        (
            "[allowlists]\npayees = 'allow\\..\\..\\payees.txt'\n",
            "[allowlists] payees must stay inside the folder of portun.toml: "
            "no absolute path and no '..'",
        ),
    ],
)
def test_invalid_sections_are_refused(tmp_path, text, message):
    with pytest.raises(ConfigError) as error:
        read(tmp_path, text)
    assert message in str(error.value)


def test_each_list_is_read_once_from_the_folder_of_portun_toml(tmp_path, monkeypatch):
    (tmp_path / "allow").mkdir()
    (tmp_path / "allow" / "payees.txt").write_text("Acme\n", encoding="utf-8")
    config = read(tmp_path, '[allowlists]\npayees = "allow/payees.txt"\nnone = "none.txt"\n')
    monkeypatch.chdir(tmp_path / "allow")
    lists = load(config)
    assert lists["payees"].values == ("Acme",)
    assert lists["none"].problem == "none.txt does not exist"


def test_a_list_written_with_backslashes_is_found(tmp_path):
    (tmp_path / "allow").mkdir()
    (tmp_path / "allow" / "payees.txt").write_text("Acme\n", encoding="utf-8")
    config = read(tmp_path, "[allowlists]\npayees = 'allow\\payees.txt'\n")
    assert load(config)["payees"].values == ("Acme",)
