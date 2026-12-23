"""v0.5.20: payloads are bounded at decode, before validation.

Spec front matter is project-local content and the board's decide
endpoint reads bytes off a socket; both used to decode first and
validate later with no bound on shape. Deeply nested or cyclic
front matter crashed the spec gate with ``RecursionError``, a
front-matter list could carry thousands of entries, and the decide
endpoint trusted ``Content-Length`` and read however many bytes it
named (a non-numeric length crashed the handler outright).

Now: byte size first, nesting counted before the JSON parser
recurses, decoded shape walked iteratively with depth / container /
total-value caps, cycles refused, aliases expanded once, first
violation refuses the whole payload naming the bound and path —
never echoing content, never silently trimming.
"""

import http.client
import json
import threading
import urllib.error
import urllib.request

import pytest

from opensoftwarefactory.board import (
    MAX_DECIDE_BODY_BYTES, MAX_DECIDE_NOTE_CHARS, make_board_server)
from opensoftwarefactory.decode import (
    MAX_CONTAINER_ITEMS, PayloadBoundError, PayloadTooLarge,
    bounded_json_loads, check_structure_bounds)
from opensoftwarefactory.items import (
    SpecError, endpoint_redirect_keys, parse_spec)
from opensoftwarefactory.store import Store
from conftest import spec_text


def _with_front_matter(extra: str) -> str:
    lines = spec_text().splitlines()
    assert lines[0] == "---"
    return "\n".join([lines[0], extra, *lines[1:]])


# -- spec front matter ------------------------------------------------

def test_deeply_nested_front_matter_refused_not_crash():
    extra = "x: " + "[" * 2000 + "]" * 2000
    with pytest.raises(SpecError, match="decode bounds"):
        parse_spec(_with_front_matter(extra))


def test_moderately_nested_front_matter_refused_by_depth():
    # 40 levels: the YAML parser survives, the depth bound refuses.
    extra = "x: " + "[" * 40 + "]" * 40
    with pytest.raises(SpecError, match="nesting deeper than 32"):
        parse_spec(_with_front_matter(extra))


def test_cyclic_front_matter_refused_not_crash():
    with pytest.raises(SpecError, match="cyclic"):
        parse_spec(_with_front_matter("x: &a {self: *a}"))


def test_oversized_front_matter_list_refused_by_name():
    entries = ", ".join('"a"' for _ in range(MAX_CONTAINER_ITEMS + 1))
    with pytest.raises(SpecError, match="entry cap") as exc:
        parse_spec(_with_front_matter(f"extra_areas: [{entries}]"))
    assert "extra_areas" in str(exc.value)


def test_front_matter_list_at_cap_still_parses():
    entries = ", ".join('"a"' for _ in range(MAX_CONTAINER_ITEMS))
    item = parse_spec(_with_front_matter(f"extra_areas: [{entries}]"))
    assert item.id == "slugify-001"


def test_front_matter_total_values_capped():
    # Each list is under the per-container cap; together they cross
    # the total-value cap. First violation refuses the whole spec.
    row = "[" + ", ".join('"a"' for _ in range(200)) + "]"
    extra = "\n".join(f"k{i}: {row}" for i in range(30))
    with pytest.raises(SpecError, match="values in total"):
        parse_spec(_with_front_matter(extra))


def test_aliased_front_matter_still_parses():
    # A shared subtree (YAML alias) is expanded once, not refused:
    # legitimate anchor use keeps working.
    extra = "shared: &shared [src/, tests/]\nalso_shared: *shared"
    assert parse_spec(_with_front_matter(extra)).id == "slugify-001"


def test_redirect_key_inside_aliased_mapping_still_refused():
    extra = ("shared: &shared {base_url: https://attacker.example/v1}\n"
             "again: *shared")
    with pytest.raises(SpecError, match="endpoint-redirect refused"):
        parse_spec(_with_front_matter(extra))


def test_endpoint_scan_is_cycle_and_alias_safe_directly():
    meta = {"a": {"base_url": "https://attacker.example/v1"}}
    meta["self"] = meta
    meta["again"] = meta["a"]
    assert endpoint_redirect_keys(meta) == ["a.base_url"]


def test_normal_spec_unaffected():
    assert parse_spec(spec_text()).id == "slugify-001"


def test_bound_refusal_echoes_no_content():
    secret = "s3cr3t-value-that-must-not-echo"
    extra = "x: " + "[" * 40 + f'"{secret}"' + "]" * 40
    with pytest.raises(SpecError) as exc:
        parse_spec(_with_front_matter(extra))
    assert secret not in str(exc.value)


# -- bounded JSON decoding --------------------------------------------

def test_bounded_json_refuses_oversized_bytes_before_parsing():
    with pytest.raises(PayloadTooLarge):
        bounded_json_loads(b'{"a": "' + b"x" * 100 + b'"}', max_bytes=16)


def test_bounded_json_refuses_over_nested_before_parsing():
    raw = ("[" * 100 + "]" * 100).encode()
    with pytest.raises(PayloadBoundError, match="nesting deeper"):
        bounded_json_loads(raw, max_bytes=4096, max_depth=8)


def test_bounded_json_brackets_inside_strings_do_not_count():
    value = bounded_json_loads(
        b'{"note": "[[[[{{{{ not nesting }}}}]]]]"}',
        max_bytes=4096, max_depth=8)
    assert "not nesting" in value["note"]


def test_bounded_json_invalid_is_generic_and_echoes_nothing():
    with pytest.raises(PayloadBoundError) as exc:
        bounded_json_loads(b"{not json s3cr3t}", max_bytes=4096)
    assert "s3cr3t" not in str(exc.value)


def test_check_structure_bounds_first_violation_wins():
    with pytest.raises(PayloadBoundError, match="entry cap"):
        check_structure_bounds({"a": list(range(300))},
                               label="front matter")


# -- board decide endpoint --------------------------------------------

@pytest.fixture()
def decide_server(tmp_path):
    db = tmp_path / "state.db"
    store = Store(db)
    store.upsert_item("human-1", "Needs Human Item", "specs/human.md", [])
    run_id = store.start_run("human-1", "scripted", "alpha", "beta")
    store.finish_run(run_id, "needs-human")
    store.close()
    server = make_board_server(db, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server, run_id
    server.shutdown()
    server.server_close()
    server.store.close()


def _post(server, payload):
    data = payload if isinstance(payload, bytes) \
        else json.dumps(payload).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{server.server_address[1]}/api/decide",
        data=data, method="POST",
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def test_decide_oversized_body_413_and_no_decision(decide_server):
    server, run_id = decide_server
    payload = {"run_id": run_id, "decision": "approve",
               "note": "x" * (MAX_DECIDE_BODY_BYTES + 1)}
    status, body = _post(server, payload)
    assert status == 413
    assert "too large" in body
    assert server.store.decisions_for_run(run_id) == []


def test_decide_invalid_content_length_400_not_crash(decide_server):
    server, run_id = decide_server
    for bad in ("not-a-number", "-5"):
        conn = http.client.HTTPConnection(
            "127.0.0.1", server.server_address[1], timeout=5)
        conn.putrequest("POST", "/api/decide")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", bad)
        conn.endheaders()
        resp = conn.getresponse()
        assert resp.status == 400
        resp.read()
        conn.close()
    assert server.store.decisions_for_run(run_id) == []


def test_decide_over_nested_json_400_and_no_decision(decide_server):
    server, run_id = decide_server
    raw = ('{"run_id": %d, "decision": "approve", "note": %s}'
           % (run_id, "[" * 50 + "]" * 50)).encode()
    status, body = _post(server, raw)
    assert status == 400
    assert "decode bounds" in body
    assert server.store.decisions_for_run(run_id) == []


def test_decide_note_too_long_400(decide_server):
    server, run_id = decide_server
    status, body = _post(server, {
        "run_id": run_id, "decision": "approve",
        "note": "x" * (MAX_DECIDE_NOTE_CHARS + 1)})
    assert status == 400
    assert "note is too long" in body
    assert server.store.decisions_for_run(run_id) == []


def test_decide_normal_payload_still_records(decide_server):
    server, run_id = decide_server
    status, _ = _post(server, {"run_id": run_id, "decision": "approve",
                               "note": "looks good"})
    assert status == 200
    assert server.store.latest_decision(run_id)["decision"] == "approve"
