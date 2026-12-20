"""The source distribution ships every public page.

``pyproject.toml`` lists the published documentation page by page, so a new page has to be
added there; this test fails if a page that the public docs link to is missing.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PUBLIC = [
    ROOT / "README.md",
    ROOT / "CHANGELOG.md",
    ROOT / "CONTRIBUTING.md",
    ROOT / "SECURITY.md",
]
LINK = re.compile(r"\]\(([^)#\s]+\.md)(?:#[^)]*)?\)")


def sdist_includes() -> list[str]:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return config["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]


def shipped(path: Path, includes: list[str]) -> bool:
    relative = "/" + path.resolve().relative_to(ROOT).as_posix()
    return any(relative == entry or relative.startswith(entry + "/") for entry in includes)


def linked_pages() -> set[Path]:
    """Markdown pages reachable from the public entry points through relative links."""
    seen: set[Path] = set()
    todo = [page.resolve() for page in PUBLIC]
    while todo:
        page = todo.pop()
        if page in seen or not page.exists():
            continue
        seen.add(page)
        for target in LINK.findall(page.read_text(encoding="utf-8")):
            if not target.startswith(("http://", "https://")):
                todo.append((page.parent / target).resolve())
    return seen


def test_every_linked_page_is_in_the_source_distribution():
    includes = sdist_includes()
    pages = linked_pages()
    assert len(pages) > 10
    missing = sorted(p.relative_to(ROOT).as_posix() for p in pages if not shipped(p, includes))
    assert missing == []


def test_every_listed_path_exists():
    assert [entry for entry in sdist_includes() if not (ROOT / entry.lstrip("/")).exists()] == []


REPOSITORY = "https://github.com/vahapogut/portun"
RELATIVE_LINK = re.compile(r"\]\((?!https?://|#|mailto:)[^)\s]+\)")


def pypi_readme_config() -> dict:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return config["tool"]["hatch"]["metadata"]["hooks"]["fancy-pypi-readme"]


def pypi_readme() -> str:
    """The README as the PyPI page shows it: the build applies these substitutions."""
    config = pypi_readme_config()
    text = "".join((ROOT / f["path"]).read_text(encoding="utf-8") for f in config["fragments"])
    for sub in config["substitutions"]:
        text = re.sub(sub["pattern"], sub["replacement"], text)
    return text


def test_the_pypi_page_has_no_relative_links():
    # PyPI shows the README without the repository, so a relative link there leads nowhere.
    assert RELATIVE_LINK.findall((ROOT / "README.md").read_text(encoding="utf-8"))
    assert RELATIVE_LINK.findall(pypi_readme()) == []


RELATIVE_SOURCE = re.compile(r'src="(?!https?://)[^"]+"')


def test_the_pypi_page_has_no_relative_image_sources():
    # PyPI fetches an image from its address; a path inside the repository shows nothing.
    assert RELATIVE_SOURCE.findall((ROOT / "README.md").read_text(encoding="utf-8"))
    text = pypi_readme()
    assert RELATIVE_SOURCE.findall(text) == []
    raw = "https://raw.githubusercontent.com/vahapogut/portun/main"
    assert f'src="{raw}/docs/images/how-it-works.png"' in text


def test_the_pypi_page_links_into_the_repository():
    text = pypi_readme()
    assert f"]({REPOSITORY}/blob/main/docs/why.md)" in text
    assert f"]({REPOSITORY}/blob/main/editors/vscode)" in text
    assert "](#roadmap)" in text


def test_the_project_links_point_at_the_repository():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    urls = config["project"]["urls"]
    assert urls["Repository"] == REPOSITORY
    assert all(url.startswith(REPOSITORY) for url in urls.values())


def test_minimum_supported_sdks_and_source_archive():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    extras = config["project"]["optional-dependencies"]
    assert extras["lsp"] == ["pygls>=2.0"]
    assert extras["anthropic"] == ["anthropic>=1.17.0"]
    assert extras["openai"] == ["openai>=1.55.3"]
    for name in (
        "editors/vscode/package.json",
        "editors/vscode/README.md",
        "editors/vscode/.gitignore",
        "editors/vscode/LICENSE",
        ".github/workflows/release.yml",
    ):
        assert shipped(ROOT / name, sdist_includes())
