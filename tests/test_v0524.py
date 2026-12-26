"""v0.5.24: static spec-bundle validation.

``osf validate`` schema-checked factory.yaml and stopped there;
duplicate ids, unresolved ``depends_on``, bad proof naming, and
dependency cycles surfaced one spec at a time at ``osf add`` — or
mid-run. ``osf validate --specs [dir]`` statically checks the
whole bundle: every spec parses through the spec gate, ids are
unique, dependencies resolve inside the bundle or against the
state DB (read read-only, never created), oversized front matter
is flagged. Nothing is executed and no model is called.
"""

import json

import yaml

from opensoftwarefactory import __version__
from opensoftwarefactory.cli import main
from opensoftwarefactory.specbundle import validate_spec_bundle
from opensoftwarefactory.store import Store


def _spec(item_id="slugify-001", extra="", criteria="",
          acceptance="python -m pytest tests/test_slugify.py -q"):
    return f"""---
id: {item_id}
areas: [src/stringtools.py, tests/]
acceptance: "{acceptance}"
{extra}{criteria}---

# {item_id} title

## What the change does

Slugify lowercases its input before joining words with dashes.

## How we will know it works

The acceptance command passes and reports its checked count.

## What it must not break

Existing slugs for already-lowercase input stay identical.
"""


def _config(tmp_path):
    cfg = tmp_path / "factory.yaml"
    cfg.write_text(yaml.safe_dump({
        "repo": ".",
        "state_db": ".osf/state.db",
        "models": {
            "build": {"provider": "scripted", "family": "alpha",
                      "responses": []},
            "critic": {"provider": "scripted", "family": "beta",
                       "responses": []},
        },
        "harness": {"name": "scripted", "writes": {}},
    }), encoding="utf-8")
    return cfg


def _bundle(tmp_path, files):
    specs = tmp_path / "specs"
    specs.mkdir(exist_ok=True)
    for name, text in files.items():
        (specs / name).write_text(text, encoding="utf-8")
    return specs


def test_version_is_0524():
    assert __version__ == "0.5.24"


def test_clean_bundle_default_dir_and_example_skipped(tmp_path, capsys):
    cfg = _config(tmp_path)
    _bundle(tmp_path, {
        "a.md": _spec("a-001"),
        "b.md": _spec("b-001", extra="depends_on: [a-001]\n",
                      criteria="criteria:\n"
                               "  - text: slugs are lowercase\n"
                               "    proof: \"test:python -m pytest "
                               "tests/ -q\"\n"
                               "  - text: page reads clearly\n"
                               "    proof: \"manual:open the page "
                               "and read it\"\n"),
        "EXAMPLE.md": "---\nid: example-001\n---\n\n# Template\n",
    })
    assert main(["-c", str(cfg), "validate", "--specs"]) == 0
    out = capsys.readouterr().out
    assert "a.md (a-001): ok" in out
    assert "b.md (b-001): ok" in out
    assert "EXAMPLE.md: skipped" in out
    assert "verdict: clean" in out
    # Static means static: the state DB was not created to answer.
    assert not (tmp_path / ".osf").exists()


def test_duplicate_ids_refused_and_named(tmp_path, capsys):
    cfg = _config(tmp_path)
    specs = _bundle(tmp_path, {
        "a.md": _spec("dup-001"),
        "b.md": _spec("dup-001"),
    })
    assert main(["-c", str(cfg), "validate", "--specs",
                 str(specs)]) == 2
    out = capsys.readouterr().out
    assert "duplicate item id 'dup-001'" in out
    assert "also declared in b.md" in out
    assert "also declared in a.md" in out
    report = validate_spec_bundle(specs)
    assert report["verdict"] == "problems"
    assert report["counts"] == {"files": 2, "items": 1, "problems": 2}


def test_unresolved_depends_on_named(tmp_path, capsys):
    cfg = _config(tmp_path)
    specs = _bundle(tmp_path, {
        "a.md": _spec("a-001", extra="depends_on: [ghost-999]\n"),
    })
    assert main(["-c", str(cfg), "validate", "--specs",
                 str(specs)]) == 2
    out = capsys.readouterr().out
    assert "depends_on 'ghost-999' does not resolve" in out
    # The same dependency resolves when the id is already known.
    report = validate_spec_bundle(specs, known_ids={"ghost-999"})
    assert report["verdict"] == "clean"


def test_depends_on_resolves_against_state_db_readonly(tmp_path, capsys):
    cfg = _config(tmp_path)
    _bundle(tmp_path, {
        "a.md": _spec("a-001", extra="depends_on: [done-001]\n"),
    })
    store = Store(tmp_path / ".osf" / "state.db")
    store.upsert_item("done-001", "Done", None, ["src/"])
    store.set_item_status("done-001", "kept")
    store.close()
    assert main(["-c", str(cfg), "validate", "--specs"]) == 0
    out = capsys.readouterr().out
    assert "registered in" in out
    assert "verdict: clean" in out


def test_unparseable_spec_reported_per_file(tmp_path, capsys):
    cfg = _config(tmp_path)
    specs = _bundle(tmp_path, {
        "good.md": _spec("good-001"),
        "broken.md": "---\nid: [unclosed\n---\n\n# Broken\n",
        "thin.md": "---\nid: thin-001\nareas: [src/]\n"
                   "acceptance: \"true\"\n---\n\n# Thin\n",
    })
    assert main(["-c", str(cfg), "validate", "--specs",
                 str(specs)]) == 2
    out = capsys.readouterr().out
    assert "good.md (good-001): ok" in out
    assert "broken.md:" in out and "problem:" in out
    assert "missing required section" in out


def test_bad_proof_name_flagged(tmp_path, capsys):
    cfg = _config(tmp_path)
    specs = _bundle(tmp_path, {
        "a.md": _spec("a-001", criteria="criteria:\n"
                                        "  - text: it feels right\n"
                                        "    proof: \"vibes:looks "
                                        "fine to me\"\n"),
    })
    assert main(["-c", str(cfg), "validate", "--specs",
                 str(specs)]) == 2
    out = capsys.readouterr().out
    assert "unknown proof kind 'vibes'" in out


def test_oversized_frontmatter_flagged(tmp_path, capsys):
    cfg = _config(tmp_path)
    big = _spec("big-001").replace(
        "areas:", "# " + "x" * 70_000 + "\nareas:", 1)
    specs = _bundle(tmp_path, {"big.md": big})
    assert main(["-c", str(cfg), "validate", "--specs",
                 str(specs)]) == 2
    out = capsys.readouterr().out
    assert "over the 65536-byte loader cap" in out


def test_dependency_cycle_named(tmp_path, capsys):
    cfg = _config(tmp_path)
    specs = _bundle(tmp_path, {
        "a.md": _spec("a-001", extra="depends_on: [b-001]\n"),
        "b.md": _spec("b-001", extra="depends_on: [a-001]\n"),
    })
    assert main(["-c", str(cfg), "validate", "--specs",
                 str(specs)]) == 2
    out = capsys.readouterr().out
    assert "dependency cycle: a-001 -> b-001 -> a-001" in out


def test_json_output_clean_and_problems(tmp_path, capsys):
    cfg = _config(tmp_path)
    specs = _bundle(tmp_path, {"a.md": _spec("a-001")})
    assert main(["-c", str(cfg), "validate", "--specs", str(specs),
                 "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["verdict"] == "clean"
    assert payload["config_problems"] == []
    assert payload["bundle"]["counts"] == {
        "files": 1, "items": 1, "problems": 0}
    assert payload["bundle"]["files"][0]["id"] == "a-001"

    (specs / "b.md").write_text(
        _spec("b-001", extra="depends_on: [ghost-999]\n"),
        encoding="utf-8")
    assert main(["-c", str(cfg), "validate", "--specs", str(specs),
                 "--json"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["verdict"] == "problems"
    rows = {r["file"]: r for r in payload["bundle"]["files"]}
    assert rows["a.md"]["problems"] == []
    assert "ghost-999" in rows["b.md"]["problems"][0]


def test_nothing_is_executed(tmp_path, capsys):
    cfg = _config(tmp_path)
    marker = tmp_path / "PWNED"
    specs = _bundle(tmp_path, {
        "a.md": _spec(
            "a-001",
            acceptance=f"touch {marker}",
            criteria="criteria:\n"
                     "  - text: marker appears\n"
                     f"    proof: \"cmd:touch {marker}\"\n"),
    })
    assert main(["-c", str(cfg), "validate", "--specs",
                 str(specs)]) == 0
    capsys.readouterr()
    assert not marker.exists()
    assert not (tmp_path / ".osf").exists()


def test_missing_and_empty_specs_dir(tmp_path, capsys):
    cfg = _config(tmp_path)
    assert main(["-c", str(cfg), "validate", "--specs",
                 str(tmp_path / "nope")]) == 2
    assert "specs directory not found" in capsys.readouterr().out
    empty = tmp_path / "empty"
    empty.mkdir()
    assert main(["-c", str(cfg), "validate", "--specs",
                 str(empty)]) == 0
    out = capsys.readouterr().out
    assert "no spec files found" in out
    assert "verdict: clean" in out


def test_invalid_config_still_checks_bundle(tmp_path, capsys):
    cfg = _config(tmp_path)
    raw = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    raw["bogus"] = 1
    cfg.write_text(yaml.safe_dump(raw), encoding="utf-8")
    specs = _bundle(tmp_path, {
        "a.md": _spec("a-001", extra="depends_on: [ghost-999]\n"),
    })
    assert main(["-c", str(cfg), "validate", "--specs",
                 str(specs)]) == 2
    out = capsys.readouterr().out
    assert "invalid" in out and "bogus" in out
    assert "state DB not consulted" in out
    assert "depends_on 'ghost-999' does not resolve" in out


def test_config_only_validate_unchanged(tmp_path, capsys):
    cfg = _config(tmp_path)
    assert main(["-c", str(cfg), "validate"]) == 0
    assert "valid" in capsys.readouterr().out
    assert main(["-c", str(cfg), "validate", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"config": str(cfg), "valid": True,
                       "problems": []}
    assert main(["-c", str(tmp_path / "missing.yaml"),
                 "validate"]) == 2
    assert "error (config)" in capsys.readouterr().err
