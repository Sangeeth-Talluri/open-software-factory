import pytest

from opensoftwarefactory.items import (SpecError, areas_overlap,
                                         items_conflict, parse_spec)
from conftest import make_item, spec_text


def test_valid_spec_parses():
    item = make_item()
    assert item.id == "slugify-001"
    assert "lowercase" in item.what
    assert item.areas == ["stringtools.py", "tests/"]
    assert item.measure is not None
    assert item.measure.direction == "not-lower"


def test_missing_section_refused():
    text = spec_text().replace("## What it must not break", "## Notes")
    with pytest.raises(SpecError, match="What it must not break"):
        parse_spec(text)


def test_empty_section_refused():
    text = spec_text().replace(
        "Make slugify lowercase its input and strip punctuation, so\n"
        '"Hello, World!" becomes "hello-world".', "x")
    with pytest.raises(SpecError, match="effectively empty"):
        parse_spec(text)


def test_missing_id_refused():
    text = spec_text().replace("id: slugify-001\n", "")
    with pytest.raises(SpecError, match="id"):
        parse_spec(text)


def test_missing_areas_refused():
    text = spec_text(areas=())
    # areas=() still emits an empty list -> invalid
    with pytest.raises(SpecError, match="areas"):
        parse_spec(text)


def test_missing_acceptance_refused():
    text = spec_text().replace('acceptance: "', 'acceptance: "')
    # remove the acceptance line entirely instead
    lines = [ln for ln in spec_text().splitlines() if not ln.startswith("acceptance:")]
    with pytest.raises(SpecError, match="acceptance"):
        parse_spec("\n".join(lines))
    parse_spec(text)  # sanity: untouched variant still parses


def test_no_front_matter_refused():
    with pytest.raises(SpecError):
        parse_spec("# Title\n\n## What the change does\n\nSomething long enough.\n")


@pytest.mark.parametrize("a,b,expected", [
    ("src/", "src/app.py", True),
    ("src/app.py", "src/", True),
    ("src/app.py", "src/app.py", True),
    ("src/app.py", "src/other.py", False),
    ("src/", "tests/", False),
    ("docs/guide.md", "src/app.py", False),
    ("src/*.py", "src/app.py", True),
    ("", "src/app.py", True),          # undeclared overlaps everything
    ("stringtools.py", "tests/", False),
])
def test_areas_overlap(a, b, expected):
    assert areas_overlap(a, b) is expected


def test_items_conflict():
    x = make_item(item_id="a", areas=("src/",))
    y = make_item(item_id="b", areas=("src/app.py",))
    z = make_item(item_id="c", areas=("docs/",))
    assert items_conflict(x, y)
    assert not items_conflict(x, z)
