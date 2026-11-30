from opensoftwarefactory.rules import list_rule_files, load_rules


def test_load_rules_concatenates_sorted_files(tmp_path):
    (tmp_path / "b.md").write_text("Rule B: be careful.")
    (tmp_path / "a.md").write_text("Rule A: be honest.")
    (tmp_path / "empty.md").write_text("   ")
    (tmp_path / "ignored.txt").write_text("not a rule file")
    text = load_rules(tmp_path)
    assert "Rule A" in text and "Rule B" in text
    assert text.index("Rule A") < text.index("Rule B")  # sorted by filename
    assert "ignored" not in text
    assert "a.md" in text and "b.md" in text


def test_load_rules_missing_inputs(tmp_path):
    assert load_rules(None) == ""
    assert load_rules(tmp_path / "does-not-exist") == ""
    assert load_rules(tmp_path) == ""  # empty directory


def test_list_rule_files(tmp_path):
    (tmp_path / "x.md").write_text("x")
    (tmp_path / "y.md").write_text("y")
    assert list_rule_files(tmp_path) == ["x.md", "y.md"]
    assert list_rule_files(None) == []
    assert list_rule_files(tmp_path / "nope") == []
