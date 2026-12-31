"""Work items and spec validation.

A work item is a markdown spec. Following the Copilot Cowork factory
practice ("no code without a markdown spec written first"), the spec
must contain three sections:

- ``## What the change does``
- ``## How we will know it works``
- ``## What it must not break``

Machine-readable fields live in YAML front matter between ``---``
markers at the top of the file:

.. code-block:: yaml

    ---
    id: slugify-001
    areas: [src/stringtools.py, tests/]
    acceptance: "python -m pytest tests/test_stringtools.py -q"
    test_paths: [tests/]
    max_attempts: 3
    same_failure_limit: 2
    human_only: []
    criteria:
      - text: slugify lowercases its input
        proof: "test:python -m pytest tests/test_stringtools.py -q"
      - text: the settings page reads clearly at phone width
        proof: "manual:open the page on a phone and read it"
    measure:
      name: existing tests still pass
      command: "python -m pytest tests/test_basics.py -q"
      count_regex: "(\\d+) passed"
      direction: not-lower
    ---

No valid spec -> the factory refuses to build. That is the spec gate.

Optional ``criteria:`` makes each acceptance criterion name its
proof. A criterion is a mapping ``{text: ..., proof: ...}`` where
the proof is ``test:<command>`` or ``cmd:<command>`` (the factory
runs the command itself, under the same honest-check rules as the
acceptance check — it must report how many items it checked), or
``flow:<description>`` / ``manual:<description>`` (proof a machine
cannot run; the run ends needs-human naming the criterion as
awaiting human proof, never as verified). A criterion without
text, without a proof, with an unknown proof kind, or with an
empty proof body is refused at the spec gate. No ``criteria:``
means exactly the behaviour specs have always had.

Front matter also may not carry endpoint/routing keys
(``base_url``, ``endpoint``, ``host``, ``provider``, ``model``,
``api_key_env``, and kin, nested or not): a spec is project-local
content and must not redirect model traffic or choose which key a
run sends. Those are operator settings — ``factory.yaml`` plus the
operator's environment — and a spec that tries is refused by name.

Front matter is also bounded at decode, before any validation:
byte size (the loader cap in ``rules.py``), then nesting depth,
per-container entry count, and total values (``decode.py``).
Over-nested, oversized, or cyclic front matter is refused by name
at the spec gate — never a crash, never silently trimmed.

Only the top-level front-matter keys ``parse_spec`` actually reads
are allowed (``ALLOWED_SPEC_KEYS``). An unknown key is refused
loudly, naming the key and the allowed set — a misspelling like
``acceptence`` or ``depends-on`` must not silently drop part of
the spec while the author believes it took effect. Endpoint-
redirect keys keep their own, earlier refusal.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .decode import PayloadBoundError, check_structure_bounds
from .errors import SpecError
from .rules import MAX_FRONTMATTER_BYTES, frontmatter_size
from .sanitize import sanitize_untrusted_text

__all__ = ["SpecError", "Measure", "Criterion", "WorkItem", "parse_spec",
           "load_spec", "areas_overlap", "items_conflict",
           "ALLOWED_SPEC_KEYS",
           "ENDPOINT_REDIRECT_KEYS", "endpoint_redirect_keys",
           "REQUIRED_SECTIONS", "PROOF_KINDS", "MECHANICAL_PROOF_KINDS",
           "HUMAN_PROOF_KINDS"]

# The only top-level front-matter keys parse_spec reads. Anything
# else is refused by name: silently ignoring an unknown key would
# let a misspelling (``acceptence``, ``depends-on``) drop part of
# the spec while the author believes it took effect. Keep this set
# in step with the ``meta.get`` reads in parse_spec below.
ALLOWED_SPEC_KEYS = frozenset({
    "id", "title", "areas", "acceptance", "test_paths",
    "max_attempts", "same_failure_limit", "human_only", "measure",
    "depends_on", "canary", "budget_tokens", "budget_cost_usd",
    "fixture", "criteria",
})

REQUIRED_SECTIONS = (
    "What the change does",
    "How we will know it works",
    "What it must not break",
)


@dataclass
class Measure:
    """A must-not-get-worse measure, evaluated before and after a build."""

    name: str
    command: str
    # Regex with one capture group extracting the numeric value. When it
    # matches a test-runner summary ("3 passed") the count is the value.
    count_regex: str = r"(\d+(?:\.\d+)?)"
    direction: str = "not-lower"  # or "not-higher"

    def extract(self, output: str) -> float | None:
        m = re.search(self.count_regex, output)
        if not m:
            return None
        try:
            return float(m.group(1))
        except ValueError:
            return None

    def is_worse(self, baseline: float, current: float) -> bool:
        if self.direction == "not-lower":
            return current < baseline
        return current > baseline


# Proof kinds a criterion may name. test:/cmd: carry a command the
# factory runs itself; flow:/manual: carry a description of proof
# only a human can supply, so they can never be machine-verified.
MECHANICAL_PROOF_KINDS = ("test", "cmd")
HUMAN_PROOF_KINDS = ("flow", "manual")
PROOF_KINDS = MECHANICAL_PROOF_KINDS + HUMAN_PROOF_KINDS


@dataclass
class Criterion:
    """One acceptance criterion and the proof it names for itself."""

    text: str
    proof_kind: str  # one of PROOF_KINDS
    proof_body: str  # command (test/cmd) or description (flow/manual)

    @property
    def proof(self) -> str:
        return f"{self.proof_kind}:{self.proof_body}"

    @property
    def is_mechanical(self) -> bool:
        """True when the factory can run the proof itself."""
        return self.proof_kind in MECHANICAL_PROOF_KINDS

    @property
    def is_human(self) -> bool:
        """True when only a human can supply the proof."""
        return self.proof_kind in HUMAN_PROOF_KINDS


@dataclass
class WorkItem:
    id: str
    title: str
    spec_text: str  # full markdown, front matter stripped
    sections: dict[str, str]
    areas: list[str]
    acceptance: str  # shell-free command string; split with shlex
    test_paths: list[str] = field(default_factory=list)
    max_attempts: int = 3
    same_failure_limit: int = 3
    human_only: list[str] = field(default_factory=list)
    measure: Measure | None = None
    source_path: str | None = None
    # v0.4 additions (all optional; defaults preserve v0.3 behaviour)
    depends_on: list[str] = field(default_factory=list)
    canary: str | None = None
    budget_tokens: int | None = None
    budget_cost_usd: float | None = None
    fixture: str | None = None
    # Invisible Unicode stripped from the spec at load, by kind
    # (see sanitize.py). Empty for a clean spec; non-empty means
    # the file carried hidden characters and the strip is on record.
    sanitized: dict[str, int] = field(default_factory=dict)
    # Acceptance criteria, each naming its own proof (see Criterion).
    # Empty when the spec declares none — the pre-criteria behaviour.
    criteria: list[Criterion] = field(default_factory=list)

    @property
    def what(self) -> str:
        return self.sections.get(REQUIRED_SECTIONS[0], "")

    @property
    def how_we_know(self) -> str:
        return self.sections.get(REQUIRED_SECTIONS[1], "")

    @property
    def must_not_break(self) -> str:
        return self.sections.get(REQUIRED_SECTIONS[2], "")


def _split_front_matter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        raise SpecError("front matter opens with --- but never closes")
    size = frontmatter_size(text)
    if size > MAX_FRONTMATTER_BYTES:
        raise SpecError(
            f"front matter is {size} bytes, over the "
            f"{MAX_FRONTMATTER_BYTES}-byte loader cap — loaders with a "
            "frontmatter cap refuse files like this; move the detail "
            "into the spec body")
    raw = text[3:end]
    try:
        meta = yaml.safe_load(raw) or {}
    except RecursionError:
        # The YAML parser recurses on nesting; an over-nested block
        # is a bound violation, not a crash. Name the bound, echo
        # none of the content.
        raise SpecError(
            "front matter exceeds decode bounds: nesting too deep "
            "to decode — flatten the front matter; detail belongs "
            "in the spec body") from None
    except yaml.YAMLError as exc:  # pragma: no cover - defensive
        raise SpecError(f"front matter is not valid YAML: {exc}") from exc
    if not isinstance(meta, dict):
        raise SpecError("front matter must be a YAML mapping")
    # Bound the decoded shape before any validation or walk touches
    # it: depth, per-container entries, total values, no cycles.
    # First violation refuses the spec, naming the bound and path.
    try:
        check_structure_bounds(meta, label="front matter")
    except PayloadBoundError as exc:
        raise SpecError(str(exc)) from None
    return meta, text[end + 4 :].lstrip("\n")


# Front-matter keys that would redirect where model traffic (and the
# operator's API key) goes, or choose which model/provider/key a run
# uses. A spec is project-local content — it can arrive from intake
# or a cloned repo — so it must never carry operator routing: model
# endpoints, providers, and key sources are set only in the
# operator's factory.yaml, with keys read from the operator's
# environment. Keys are compared normalized (case, ``-``/``_`` and
# spaces ignored), so ``base-url`` and ``baseUrl`` count too, and
# the scan is recursive: a nested ``models:`` mapping cannot smuggle
# one in. Refusal is loud and names the key — silently ignoring it
# would let an author believe the redirect took effect.
ENDPOINT_REDIRECT_KEYS = frozenset({
    "baseurl", "apibase", "apibaseurl", "modelbaseurl",
    "endpoint", "apiendpoint", "modelendpoint", "webhookurl",
    "host", "apihost", "modelhost",
    "provider", "model", "models",
    "apikey", "apikeyenv", "keyenv",
})


def _normalize_key(key) -> str:
    return re.sub(r"[-_\s]", "", str(key)).lower()


def endpoint_redirect_keys(meta: dict) -> list[str]:
    """Endpoint/routing keys found anywhere in spec front matter,
    as dotted paths (``models.build.base_url``), sorted.

    The walk is iterative and expands each container once, so an
    aliased or cyclic structure handed straight to this function
    cannot make the scan itself recurse or fan out — a redirect
    key inside a shared subtree is still found at its first path.
    (Specs arriving through ``parse_spec`` are already refused
    earlier if cyclic or over the decode bounds.)
    """
    found: list[str] = []
    expanded: set[int] = set()
    stack: list[tuple] = [(meta, "")]
    while stack:
        node, prefix = stack.pop()
        if isinstance(node, dict):
            if id(node) in expanded:
                continue
            expanded.add(id(node))
            for key, value in reversed(list(node.items())):
                path = f"{prefix}.{key}" if prefix else str(key)
                if _normalize_key(key) in ENDPOINT_REDIRECT_KEYS:
                    found.append(path)
                stack.append((value, path))
        elif isinstance(node, list):
            if id(node) in expanded:
                continue
            expanded.add(id(node))
            for i in range(len(node) - 1, -1, -1):
                stack.append((node[i], f"{prefix}[{i}]"))
    return sorted(found)


def _extract_sections(body: str) -> dict[str, str]:
    """Split markdown body on '## ' headings."""
    sections: dict[str, str] = {}
    current: str | None = None
    buf: list[str] = []
    for line in body.splitlines():
        if line.startswith("## "):
            if current is not None:
                sections[current] = "\n".join(buf).strip()
            current = line[3:].strip()
            buf = []
        elif current is not None:
            buf.append(line)
    if current is not None:
        sections[current] = "\n".join(buf).strip()
    return sections


def _extract_title(body: str, meta: dict) -> str:
    for line in body.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    if meta.get("title"):
        return str(meta["title"])
    return ""


def _parse_criteria(meta: dict) -> list[Criterion]:
    """Validate the optional ``criteria:`` front-matter list.

    Absent means no criteria (today's behaviour, unchanged). When
    present it must be a list of mappings, each with non-empty
    ``text`` and a ``proof`` of the form ``<kind>:<body>`` with a
    known kind and a non-empty body. Every refusal names the
    criterion index, so the author can find the broken entry.
    """
    if "criteria" not in meta:
        return []
    raw = meta["criteria"]
    if not isinstance(raw, list):
        raise SpecError(
            "'criteria' must be a list of {text, proof} mappings")
    criteria: list[Criterion] = []
    for i, entry in enumerate(raw):
        where = f"criteria[{i}]"
        if not isinstance(entry, dict):
            raise SpecError(
                f"{where} must be a mapping with 'text' and 'proof'")
        text = entry.get("text")
        if not isinstance(text, str) or not text.strip():
            raise SpecError(
                f"{where} has no 'text' — every criterion must say "
                "what it claims")
        proof = entry.get("proof")
        if not isinstance(proof, str) or not proof.strip():
            raise SpecError(
                f"{where} has no 'proof' — every criterion must name "
                "its proof (test:/cmd:/flow:/manual:)")
        kind, sep, body = proof.strip().partition(":")
        kind = kind.strip().lower()
        body = body.strip()
        if not sep or kind not in PROOF_KINDS:
            raise SpecError(
                f"{where} has unknown proof kind {kind!r} — proof "
                "must start with test:, cmd:, flow:, or manual:")
        if not body:
            raise SpecError(
                f"{where} has an empty proof body after {kind!r} — "
                "name the command or describe the human proof")
        criteria.append(Criterion(text=text.strip(), proof_kind=kind,
                                  proof_body=body))
    return criteria


def _unknown_key_label(key) -> str:
    """An unknown front-matter key, named, with a did-you-mean hint
    when it looks like a misspelling of an allowed key."""
    label = repr(key)
    if not isinstance(key, str):
        return label
    # ``depends-on`` / ``Depends_On`` mean ``depends_on``: compare
    # with case and separators normalized before fuzzy matching.
    normalized = re.sub(r"[-\s]+", "_", key).lower()
    if normalized in ALLOWED_SPEC_KEYS:
        return f"{label} (did you mean {normalized!r}?)"
    close = difflib.get_close_matches(
        key, sorted(ALLOWED_SPEC_KEYS), n=1, cutoff=0.7)
    if close:
        return f"{label} (did you mean {close[0]!r}?)"
    return label


def parse_spec(text: str, source_path: str | None = None) -> WorkItem:
    """Parse and validate a spec. Raises SpecError on any problem."""
    text, sanitized = sanitize_untrusted_text(text)
    meta, body = _split_front_matter(text)
    redirect = endpoint_redirect_keys(meta)
    if redirect:
        raise SpecError(
            "endpoint-redirect refused: spec front matter may not set "
            + ", ".join(repr(k) for k in redirect)
            + " — model endpoints, providers, and API-key sources are "
            "operator configuration (factory.yaml, keys from the "
            "operator's environment), never spec content; remove the "
            "key(s) from the spec")
    unknown = [k for k in meta if k not in ALLOWED_SPEC_KEYS]
    if unknown:
        raise SpecError(
            "unknown spec front-matter key(s): "
            + ", ".join(_unknown_key_label(k)
                        for k in sorted(unknown, key=str))
            + " — allowed keys are: "
            + ", ".join(sorted(ALLOWED_SPEC_KEYS))
            + "; an unknown key is refused rather than silently "
            "ignored, so a misspelled key cannot drop part of the "
            "spec — remove or rename the key(s), and put detail "
            "that is not a spec parameter in the spec body")
    sections = _extract_sections(body)

    problems: list[str] = []
    for name in REQUIRED_SECTIONS:
        if name not in sections:
            problems.append(f"missing required section '## {name}'")
        elif len(sections[name]) < 10:
            problems.append(f"section '## {name}' is effectively empty")

    item_id = str(meta.get("id") or "").strip()
    if not item_id:
        problems.append("front matter must set a non-empty 'id'")
    title = _extract_title(body, meta)
    if not title:
        problems.append("spec must have a '# Title' heading (or 'title' in front matter)")

    areas = meta.get("areas") or []
    if not isinstance(areas, list) or not areas:
        problems.append("front matter must declare non-empty 'areas' (files/areas this item touches)")
    acceptance = str(meta.get("acceptance") or "").strip()
    if not acceptance:
        problems.append("front matter must set 'acceptance' (the check command the factory runs itself)")

    if problems:
        raise SpecError("invalid spec: " + "; ".join(problems))

    measure = None
    raw_measure = meta.get("measure")
    if raw_measure:
        if not isinstance(raw_measure, dict) or not raw_measure.get("command"):
            raise SpecError("'measure' must be a mapping with at least a 'command'")
        direction = str(raw_measure.get("direction", "not-lower"))
        if direction not in ("not-lower", "not-higher"):
            raise SpecError("measure.direction must be 'not-lower' or 'not-higher'")
        measure = Measure(
            name=str(raw_measure.get("name", "measure")),
            command=str(raw_measure["command"]),
            count_regex=str(raw_measure.get("count_regex", Measure.count_regex)),
            direction=direction,
        )

    test_paths = meta.get("test_paths") or []
    human_only = meta.get("human_only") or []

    depends_on = meta.get("depends_on") or []
    if not isinstance(depends_on, list):
        raise SpecError("'depends_on' must be a list of work-item ids")
    depends_on = [str(d).strip() for d in depends_on if str(d).strip()]
    if item_id in depends_on:
        raise SpecError(f"item '{item_id}' cannot depend on itself")

    canary = meta.get("canary")
    if canary is not None and not str(canary).strip():
        raise SpecError("'canary' must be a non-empty command when set")

    budget_tokens = meta.get("budget_tokens")
    if budget_tokens is not None:
        try:
            budget_tokens = int(budget_tokens)
        except (TypeError, ValueError):
            raise SpecError("'budget_tokens' must be a positive integer") from None
        if budget_tokens <= 0:
            raise SpecError("'budget_tokens' must be a positive integer")
    budget_cost = meta.get("budget_cost_usd")
    if budget_cost is not None:
        try:
            budget_cost = float(budget_cost)
        except (TypeError, ValueError):
            raise SpecError("'budget_cost_usd' must be a positive number") from None
        if budget_cost <= 0:
            raise SpecError("'budget_cost_usd' must be a positive number")

    criteria = _parse_criteria(meta)

    fixture = meta.get("fixture")
    if fixture is not None and not str(fixture).strip():
        raise SpecError("'fixture' must be a non-empty fixture path when set")

    return WorkItem(
        id=item_id,
        title=title,
        spec_text=body.strip(),
        sections=sections,
        areas=[str(a) for a in areas],
        acceptance=acceptance,
        test_paths=[str(p) for p in test_paths],
        max_attempts=int(meta.get("max_attempts", 3)),
        same_failure_limit=int(meta.get("same_failure_limit", 3)),
        human_only=[str(h) for h in human_only],
        measure=measure,
        source_path=source_path,
        depends_on=depends_on,
        canary=str(canary).strip() if canary else None,
        budget_tokens=budget_tokens,
        budget_cost_usd=budget_cost,
        fixture=str(fixture).strip() if fixture else None,
        sanitized=sanitized,
        criteria=criteria,
    )


def load_spec(path: str | Path) -> WorkItem:
    p = Path(path)
    return parse_spec(p.read_text(encoding="utf-8"), source_path=str(p))


def areas_overlap(a: str, b: str) -> bool:
    """Do two declared touch-areas overlap?

    Areas are path-ish strings. They overlap when equal, when one is a
    directory prefix of the other, or when they share a directory
    prefix segment-by-segment up to a common file parent. Glob-ish
    trailing components ('src/', 'src/*.py') are treated as their
    directory part.
    """
    def norm(x: str) -> list[str]:
        x = x.strip().replace("\\", "/")
        parts = [seg for seg in x.split("/") if seg and seg != "."]
        # Drop a trailing glob segment like '*.py'
        if parts and ("*" in parts[-1]):
            parts = parts[:-1]
        return parts

    pa, pb = norm(a), norm(b)
    if not pa or not pb:
        return True  # an undeclared/empty area overlaps everything
    # Directory-prefix overlap: one is a prefix of the other.
    n = min(len(pa), len(pb))
    if pa[:n] == pb[:n]:
        # If the shorter one names a file (has an extension in its last
        # segment) and they differ beyond it, they are sibling files.
        shorter = pa if len(pa) <= len(pb) else pb
        if len(pa) != len(pb) and "." in shorter[-1]:
            return False
        return True
    return False


def items_conflict(x: WorkItem, y: WorkItem) -> bool:
    return any(areas_overlap(a, b) for a in x.areas for b in y.areas)
