"""The launch drafts in ``docs/launch`` claim only what the repository backs.

They are drafts for a person to post: nothing here sends anything anywhere. The tests keep
them honest in the ways a test can: code they show is real, links are ones the public
documentation already checked, the limits are stated, and no numbers are invented.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LAUNCH = ROOT / "docs" / "launch"
if (ROOT / "PKG-INFO").is_file() and not LAUNCH.exists():
    pytest.skip("Launch drafts are repository-only", allow_module_level=True)
NAMES = ["README.md", "show-hn.md", "post.md", "short-posts.md", "faq.md", "checklist.md"]
DRAFTS = [LAUNCH / name for name in NAMES]
POSTS = [LAUNCH / name for name in ("show-hn.md", "post.md", "short-posts.md")]
FENCE = re.compile(r"^```(\w*)\n(.*?)^```\n", re.DOTALL | re.MULTILINE)
URL = re.compile(r"https?://[^\s)>\]`\"]+")
LINK = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")
REPOSITORY = "https://github.com/vahapogut/portun"
OWN = (REPOSITORY, "https://pypi.org/project/portun/")
SOURCES = [
    "README.md",
    "docs/why.md",
    "SECURITY.md",
    "CHANGELOG.md",
    "examples/research_agent/sources.txt",
]


def scenarios() -> int:
    """How many attack scenarios the suite has: one folder each."""
    return len(
        [d for d in (ROOT / "tests" / "attacks").iterdir() if d.is_dir() and d.name[0] == "a"]
    )


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def squeeze(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.strip().splitlines())


def shown_elsewhere() -> str:
    """Text whose code blocks and outputs are already checked by other tests."""
    pages = [ROOT / "README.md", *sorted((ROOT / "examples").rglob("*.portun"))]
    pages += sorted((ROOT / "examples").rglob("*.expected"))
    pages += sorted((ROOT / "tests" / "snapshots").glob("*.txt"))
    return "\n\n".join(squeeze(read(page)) for page in pages)


def test_the_drafts_exist():
    assert sorted(p.name for p in LAUNCH.glob("*.md")) == sorted(NAMES)


def test_the_show_hn_title_fits():
    text = read(LAUNCH / "show-hn.md")
    assert len(re.findall(r"^Title: Show HN: .+$", text, re.MULTILINE)) == 1
    titles = re.findall(r"Show HN: .+$", text, re.MULTILINE)
    assert len(titles) == 3
    assert [title for title in titles if len(title) > 80] == []


def x_posts() -> list[str]:
    """The posts of the X thread in short-posts.md, each on one line as it is posted."""
    text = read(LAUNCH / "short-posts.md")
    thread = text[text.index("\n## X\n") :]
    thread = thread[: thread.index("\n## ", 1)]
    posts = re.split(r"\n\n(?=\d+/ )", thread)[1:]
    return [" ".join(post.split()) for post in posts]


def test_every_post_of_the_x_thread_fits_in_280_characters():
    posts = x_posts()
    assert [post[:3] for post in posts] == ["1/ ", "2/ ", "3/ ", "4/ ", "5/ ", "6/ "]
    assert [(post[:2], len(post)) for post in posts if len(post) > 280] == []


def test_the_longer_post_has_its_working_title():
    assert read(LAUNCH / "post.md").startswith("# Prompt injection should be a compiler error\n")


@pytest.mark.parametrize("draft", DRAFTS, ids=NAMES)
def test_code_in_a_draft_is_shown_and_tested_elsewhere(draft: Path):
    known = shown_elsewhere()
    for language, body in FENCE.findall(read(draft)):
        assert language in ("text", "bash", "python"), f"{draft.name}: a {language} block"
        assert squeeze(body) in known, (
            f"{draft.name}: this block is not in the README or an example:\n{body}"
        )


@pytest.mark.parametrize("draft", DRAFTS, ids=NAMES)
def test_every_address_in_a_draft_is_one_the_public_pages_use(draft: Path):
    known = "\n".join(read(ROOT / name) for name in SOURCES)
    for url in URL.findall(read(draft)):
        url = url.rstrip(".,;:")
        attacker = url.startswith("https://evil.example/")  # the example of an attack
        if attacker or url.startswith(OWN) or url.startswith("https://news.ycombinator.com/"):
            continue
        assert url in known, f"{draft.name}: {url} is not in {', '.join(SOURCES)}"


@pytest.mark.parametrize("draft", DRAFTS, ids=NAMES)
def test_relative_links_of_a_draft_resolve(draft: Path):
    targets = [t for t in LINK.findall(read(draft)) if not t.startswith(("http://", "https://"))]
    assert [t for t in targets if not (draft.parent / t).exists()] == []


@pytest.mark.parametrize("post", POSTS, ids=[p.name for p in POSTS])
def test_a_post_names_the_work_it_builds_on_and_the_limits(post: Path):
    text = read(post)
    assert "CaMeL" in text
    assert "FIDES" in text
    assert "alpha" in text
    assert re.search(r"written (\(or reviewed\) )?ahead of time|written before", text)
    assert re.search(r"declarations?[^.]* (is|are) believed", text)
    assert "GHSA-9476-pw48-2w23" in text


@pytest.mark.parametrize("draft", DRAFTS, ids=NAMES)
def test_a_draft_has_no_numbers_of_its_own(draft: Path):
    """Percentages and benchmark scores stay out: Portun's are in docs/agentdojo/results.md
    with their limits, and other people's in why.md."""
    text = FENCE.sub("", read(draft))
    assert re.findall(r"\d+(?:\.\d+)?\s?%", text) == []
    assert not re.search(r"\b(users|customers|companies) (use|rely|trust)", text)


def test_the_counts_in_the_drafts_are_the_real_ones():
    words = {13: "thirteen"}
    text = "\n".join(read(p) for p in DRAFTS)
    for count in re.findall(r"(\w+) attack scenarios", text):
        assert count.lower() == words[scenarios()]


def test_the_faq_answers_the_five_questions():
    text = read(LAUNCH / "faq.md").lower()
    for phrase in (
        "why a new language and not a library",
        "how is it different from camel and fides",
        "where the model chooses the tools",
        "why was there a high advisory on the first day",
        "who maintains it",
        "how can i contribute",
    ):
        assert phrase in text, phrase


def test_the_checklist_is_an_ordered_list_of_things_for_a_person():
    text = read(LAUNCH / "checklist.md")
    steps = re.findall(r"^(\d+)\. ", text, re.MULTILINE)
    assert steps == [str(n) for n in range(1, len(steps) + 1)]
    assert len(steps) >= 8


def test_the_drafts_are_not_published_with_the_package():
    import tomllib

    config = tomllib.loads(read(ROOT / "pyproject.toml"))
    includes = config["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]
    assert not any(entry.startswith("/docs/launch") for entry in includes)


@pytest.mark.parametrize("post", POSTS, ids=[p.name for p in POSTS])
def test_a_post_says_who_reviewed_the_code(post: Path):
    text = " ".join(read(post).split())
    assert "not an independent audit" in text
    assert "No independent security audit has been done" in text


def test_the_faq_says_the_same_about_the_review():
    text = " ".join(read(LAUNCH / "faq.md").split())
    assert "not an independent audit" in text
    assert "No independent security audit has been done" in text


def test_the_faq_answers_what_a_viewer_does_with_the_notes():
    text = " ".join(read(LAUNCH / "faq.md").split())
    assert "what if another program reads what the agent wrote?" in text.lower()
    assert "outside Portun's view" in text


def test_the_threat_model_names_content_that_another_program_processes():
    text = " ".join(
        read(ROOT / "docs" / "threat-model.md").split("## Limits of the protection")[1].split()
    )
    assert "What another program does with a file is outside Portun's view" in text
    assert "Markdown" in text
    assert "HTML" in text


def test_the_readme_says_that_no_independent_audit_was_done():
    section = read(ROOT / "README.md").split("\n## Security\n", 1)[1].split("\n## ", 1)[0]
    text = " ".join(section.split())
    assert "No independent security audit has been done" in text
    assert "The review was the maintainer's own, not an independent audit." in text


PUBLIC_TEXTS = [
    *DRAFTS,
    ROOT / "docs" / "friction-log.md",
    ROOT / "examples" / "research_agent" / "README.md",
]


@pytest.mark.parametrize("page", PUBLIC_TEXTS, ids=[p.name for p in PUBLIC_TEXTS])
def test_nobody_outside_is_said_to_have_found_the_leak(page: Path):
    """The leak through the notes file was found by the same review as the rest."""
    text = " ".join(read(page).split()).lower()
    assert "outside trial" not in text
    assert "person who found" not in text


@pytest.mark.parametrize("name", ["faq.md", "post.md", "show-hn.md"])
def test_a_draft_says_what_is_left_after_the_notes_are_defused(name: str):
    text = " ".join(read(LAUNCH / name).split())
    assert "loads by itself" in text
    assert "clickable" in text


def test_the_example_does_not_promise_more_than_the_trial_showed():
    for page in (
        ROOT / "docs" / "friction-log.md",
        ROOT / "examples" / "research_agent" / "README.md",
    ):
        text = " ".join(read(page).split())
        assert "36 ways" in text, page.name
        assert "five Markdown renderers" in text, page.name
        assert "33" in text, page.name
        assert "clickable" in text, page.name
        assert "diagram" in text, page.name
    program = read(ROOT / "examples" / "research_agent" / "main.portun")
    assert "a link only to a page of the source list" not in program
    assert "clickable" in program
