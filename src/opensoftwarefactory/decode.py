"""Bounded decoding for payloads the factory did not write itself.

Two decode surfaces take structured input from outside the operator's
own configuration: spec front matter (project-local content — it can
arrive from intake or a cloned repo) and the board's decide endpoint
(bytes off a socket). Both used to decode first and validate later,
with no bound on shape: deeply nested front matter crashed the spec
gate with ``RecursionError`` instead of a clean refusal, a cyclic
YAML alias did the same, a front-matter list could carry thousands
of entries, and the decide endpoint trusted ``Content-Length`` and
read however many bytes it named.

The rule here: bound at decode, before schema validation. Byte size
is checked before any parsing; JSON nesting is counted (string
contents excluded) before the parser recurses into it; the decoded
structure is walked iteratively — never recursively — and the first
bound crossed refuses the whole payload, naming the bound and where
it was crossed, never echoing payload content. Shared substructures
(YAML aliases) are expanded once, so an alias fan-out cannot make
the walk itself the blow-up, and a cycle is refused outright:
front matter and request bodies are trees, not graphs.

Bounds are generous on purpose. They exist to turn crashes and
unbounded reads into clean refusals, not to squeeze legitimate
specs: a real spec's front matter is a handful of fields, a few
dozen list entries at most, nested two or three deep.
"""

from __future__ import annotations

import json

__all__ = [
    "PayloadBoundError", "PayloadTooLarge",
    "MAX_STRUCTURE_DEPTH", "MAX_CONTAINER_ITEMS", "MAX_STRUCTURE_NODES",
    "check_structure_bounds", "bounded_json_loads",
]

# Defaults for spec front matter (whose bytes are already capped by
# the frontmatter loader cap in rules.py). Depth 32 is far past any
# real front matter (criteria entries nest 3 deep) and far short of
# where recursive walkers start to strain.
MAX_STRUCTURE_DEPTH = 32
MAX_CONTAINER_ITEMS = 256
MAX_STRUCTURE_NODES = 4096


class PayloadBoundError(ValueError):
    """A payload crossed a decode bound, or was not decodable at all.

    Messages name the bound and the path where it was crossed; they
    never echo payload content.
    """


class PayloadTooLarge(PayloadBoundError):
    """The payload's byte size crossed its cap before decoding."""


def _path_segment(key) -> str:
    text = str(key)
    if len(text) > 40:
        text = text[:40] + "…"
    return text


def check_structure_bounds(value, *, max_depth: int = MAX_STRUCTURE_DEPTH,
                           max_container_items: int = MAX_CONTAINER_ITEMS,
                           max_nodes: int = MAX_STRUCTURE_NODES,
                           label: str = "payload") -> None:
    """Refuse a decoded structure that crosses a shape bound.

    Iterative depth-first walk, first violation wins. ``max_depth``
    counts nested containers (a flat mapping is depth 1);
    ``max_container_items`` caps any single list/mapping/set;
    ``max_nodes`` caps the total values visited, keys included.
    A container reached again through an alias is counted once and
    not re-expanded; a container that contains itself (a cycle) is
    refused. Raises :class:`PayloadBoundError`.
    """
    nodes = 0
    expanded: set[int] = set()
    ancestors: set[int] = set()
    # Stack entries: (value, depth, path, is_exit_marker).
    stack: list[tuple] = [(value, 1, "", False)]
    while stack:
        node, depth, path, is_exit = stack.pop()
        if is_exit:
            ancestors.discard(id(node))
            continue
        nodes += 1
        if nodes > max_nodes:
            raise PayloadBoundError(
                f"{label} exceeds decode bounds: more than "
                f"{max_nodes} values in total")
        if isinstance(node, dict):
            items = list(node.items())
        elif isinstance(node, (list, tuple, set, frozenset)):
            items = [(i, v) for i, v in enumerate(node)]
        else:
            continue  # scalar: counted, nothing to expand
        if depth > max_depth:
            raise PayloadBoundError(
                f"{label} exceeds decode bounds: nesting deeper "
                f"than {max_depth} levels at '{path or label}'")
        if len(items) > max_container_items:
            raise PayloadBoundError(
                f"{label} exceeds decode bounds: "
                f"'{path or label}' holds {len(items)} entries, "
                f"over the {max_container_items}-entry cap")
        if id(node) in ancestors:
            raise PayloadBoundError(
                f"{label} exceeds decode bounds: cyclic structure "
                f"at '{path or label}' — payloads must be trees, "
                "not graphs")
        if id(node) in expanded:
            continue  # alias to an already-checked subtree
        expanded.add(id(node))
        ancestors.add(id(node))
        stack.append((node, depth, path, True))
        for key, child in reversed(items):
            if isinstance(node, dict):
                child_path = (f"{path}.{_path_segment(key)}"
                              if path else _path_segment(key))
                # Keys are values too: a container key counts and
                # is itself bound-checked.
                stack.append((key, depth + 1, child_path, False))
            else:
                child_path = f"{path}[{key}]"
            stack.append((child, depth + 1, child_path, False))


def _json_nesting_depth(text: str) -> int:
    """Deepest bracket nesting in JSON text, string contents and
    escapes excluded. Counted before parsing so an over-nested
    payload is refused before the parser recurses into it."""
    depth = deepest = 0
    in_string = escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            deepest = max(deepest, depth)
        elif ch in "]}":
            depth = max(0, depth - 1)
    return deepest


def bounded_json_loads(raw: bytes, *, max_bytes: int,
                       max_depth: int = MAX_STRUCTURE_DEPTH,
                       max_container_items: int = MAX_CONTAINER_ITEMS,
                       max_nodes: int = MAX_STRUCTURE_NODES,
                       label: str = "payload"):
    """Decode JSON bytes under byte, nesting, and shape bounds.

    Byte size is refused before decoding (:class:`PayloadTooLarge`);
    nesting is counted before the parser runs; the decoded structure
    passes :func:`check_structure_bounds` before any caller schema
    validation. Undecodable input raises :class:`PayloadBoundError`
    with a generic message — parser detail and payload content are
    never echoed to the caller.
    """
    if len(raw) > max_bytes:
        raise PayloadTooLarge(
            f"{label} is {len(raw)} bytes, over the "
            f"{max_bytes}-byte decode cap")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise PayloadBoundError(f"{label} is not valid UTF-8") from None
    if _json_nesting_depth(text) > max_depth:
        raise PayloadBoundError(
            f"{label} exceeds decode bounds: nesting deeper "
            f"than {max_depth} levels")
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        raise PayloadBoundError(f"{label} is not valid JSON") from None
    check_structure_bounds(value, max_depth=max_depth,
                           max_container_items=max_container_items,
                           max_nodes=max_nodes, label=label)
    return value
