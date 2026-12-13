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
