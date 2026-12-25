"""Blind check design: checks from the contract, not the patch.

A verification check designed after reading the candidate change
tends to test the change's own assumptions — the cases the author
already thought of, phrased the way the implementation phrases
them. Designing the checks from the spec alone, before (or
without) seeing any diff, keeps them aimed at the contract: what
the spec promised, in the spec's words.

``design_blind_check_plan`` therefore takes exactly one input —
the parsed work item — and derives a deterministic check plan
from its contract fields only: the acceptance command, each
criterion and the proof it names, the canary, and the
must-not-get-worse measure. Diff/patch inputs are refused by
name, never read and never echoed: there is no parameter through
which an implementation can leak into the design. The plan
records its provenance ("designed from spec only, diff not
seen") with a digest of the canonical contract, so a later
reader can tell which spec version the checks were designed
against, and flags every acceptance claim that no mechanical
check covers:

- a criterion whose proof is ``flow:``/``manual:`` has no
  mechanical check — it awaits human proof, named as such;
- a bullet claim in "How we will know it works" that matches no
  declared criterion is uncovered — the generic acceptance
  command does not count as covering a specific claim, because
  nothing maps it to that claim;
- a spec with no criteria and no bullet claims declares nothing
  checkable per claim, and says so instead of looking complete.

The plan is read-only and advisory: it runs nothing, edits
nothing, and weakens no verify gate. It is the design step; the
factory's existing checks, canary, revert test, and critic still
decide what is kept. Secret-shaped values in spec text or
commands are redacted from every rendered string — a plan is
meant to be shared, and sharing must not carry a credential.
"""

from __future__ import annotations

import hashlib
import json
import re

from .errors import SpecError
from .items import WorkItem

PROVENANCE = "designed from spec only, diff not seen"

# Contract fields the design is allowed to see. Anything else
# about a run — above all the candidate diff — is not an input.
DESIGNED_FROM = (
    "acceptance", "criteria", "canary", "measure",
    "sections.how_we_will_know_it_works", "areas", "test_paths",
    "human_only",
)

_REFUSED_INPUTS = ("diff", "patch")

# Secret-shaped assignments in spec text/commands. The key name is
# kept (it says what was there); the value never renders.
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|refresh[_-]?token"
    r"|client[_-]?secret|password|passwd|secret|token|credential)"
    r"(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|\S+)")
_SECRET_FLAG = re.compile(
    r"(?i)(--(?:api-key|access-token|auth-token|password|secret|token)"
    r")(\s+)(\"[^\"]*\"|'[^']*'|\S+)")
_BEARER = re.compile(r"(?i)\b(bearer\s+)\S+")
_URL_CREDENTIAL = re.compile(r"(://[^/\s:@]+:)[^/\s@]+(@)")


def redact_secrets(text: str) -> str:
    """Replace secret-shaped values with ``[redacted]``, keeping
    the key/flag name. Applied to every string the plan renders,
    human or JSON."""
    text = _URL_CREDENTIAL.sub(r"\1[redacted]\2", text)
    text = _BEARER.sub(r"\1[redacted]", text)
    text = _SECRET_FLAG.sub(r"\1\2[redacted]", text)
    text = _SECRET_ASSIGNMENT.sub(r"\1\2[redacted]", text)
    return text


def _canonical_contract(item: WorkItem) -> dict:
    """The contract fields the design saw, in a stable shape for
    digesting. Source path is deliberately excluded: the digest
    identifies the contract, not where the file sat."""
    return {
        "id": item.id,
        "title": item.title,
        "sections": {k: item.sections[k] for k in sorted(item.sections)},
        "areas": list(item.areas),
        "acceptance": item.acceptance,
        "test_paths": list(item.test_paths),
        "human_only": list(item.human_only),
        "canary": item.canary,
        "measure": (
            {"name": item.measure.name, "command": item.measure.command,
             "count_regex": item.measure.count_regex,
             "direction": item.measure.direction}
            if item.measure else None),
        "criteria": [
            {"text": c.text, "proof_kind": c.proof_kind,
             "proof_body": c.proof_body}
            for c in item.criteria],
    }


def spec_digest(item: WorkItem) -> str:
    """SHA-256 of the canonical contract, ``sha256:<hex>``."""
    blob = json.dumps(_canonical_contract(item), sort_keys=True,
                      ensure_ascii=False).encode("utf-8")
    return "sha256:" + hashlib.sha256(blob).hexdigest()


_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.+?)\s*$")

_STOPWORDS = frozenset({
    "a", "an", "the", "and", "or", "of", "to", "in", "on", "for",
    "with", "without", "is", "are", "be", "it", "its", "this",
    "that", "when", "then", "must", "should", "will", "we",
})


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", text.lower())
            if t not in _STOPWORDS}


def body_claims(item: WorkItem) -> list[str]:
    """Bullet claims from "How we will know it works" — acceptance
    claims the author wrote in prose, whether or not they were
    also declared as criteria."""
    claims = []
    for line in item.how_we_know.splitlines():
        m = _BULLET.match(line)
        if m and len(m.group(1)) >= 8:
            claims.append(m.group(1).strip())
    return claims


def _match_criterion(claim: str, item: WorkItem) -> int | None:
    """Index of the criterion a prose claim restates, by content
    token overlap (deterministic; no model). A paraphrase that
    shares too few words matches nothing and is flagged for a
    human to map — a false flag is safer than a false cover."""
    claim_tokens = _tokens(claim)
    if not claim_tokens:
        return None
    best: int | None = None
    best_score = 0.0
    for i, crit in enumerate(item.criteria):
        crit_tokens = _tokens(crit.text)
        if not crit_tokens:
            continue
        score = len(claim_tokens & crit_tokens) / min(
            len(claim_tokens), len(crit_tokens))
        if score > best_score:
            best, best_score = i, score
    return best if best_score >= 0.65 else None


def design_blind_check_plan(item: WorkItem, *, diff=None,
                            patch=None) -> dict:
    """Design the check plan for ``item`` from its spec contract
    only. Passing a diff or patch — in any form — is refused:
    the whole point is that the design never sees one. The
    refused value is never read, stored, or echoed."""
    for name, value in (("diff", diff), ("patch", patch)):
        if value is not None:
            raise SpecError(
                f"blind check design refused: a {name} input was "
                "offered — checks are designed from the spec only, "
                "so the candidate change cannot shape its own "
                "verification; drop the "
                f"{name} and design from the contract")

    checks: list[dict] = [{
        "name": "acceptance",
        "kind": "command",
        "command": redact_secrets(item.acceptance),
        "source_field": "acceptance",
        "covers_criteria": [],
        "expectation": "exit 0 and reports how many items it "
                       "checked (>= 1); covers the item overall, "
                       "not any single criterion by name",
    }]
    if item.canary:
        checks.append({
            "name": "canary",
            "kind": "canary",
            "command": redact_secrets(item.canary),
            "source_field": "canary",
            "covers_criteria": [],
            "expectation": "must FAIL against its deliberately "
                           "broken input, proving the acceptance "
                           "check can fail",
        })
    if item.measure:
        checks.append({
            "name": f"measure: {redact_secrets(item.measure.name)}",
            "kind": "measure",
            "command": redact_secrets(item.measure.command),
            "source_field": "measure",
            "covers_criteria": [],
            "expectation": f"value must be {item.measure.direction} "
                           "versus its pre-change baseline",
        })

    criteria_rows: list[dict] = []
    uncovered: list[dict] = []
    for i, crit in enumerate(item.criteria):
        if crit.is_mechanical:
            name = f"criterion-{i + 1}"
            checks.append({
                "name": name,
                "kind": crit.proof_kind,
                "command": redact_secrets(crit.proof_body),
                "source_field": f"criteria[{i}].proof",
                "covers_criteria": [i],
                "expectation": "exit 0 and reports how many items "
                               "it checked (>= 1)",
            })
            criteria_rows.append({
                "index": i, "text": redact_secrets(crit.text),
                "proof_kind": crit.proof_kind,
                "status": "covered", "covered_by": [name],
            })
        else:
            criteria_rows.append({
                "index": i, "text": redact_secrets(crit.text),
                "proof_kind": crit.proof_kind,
                "status": "human_proof_only", "covered_by": [],
            })
            uncovered.append({
                "kind": "human_proof_only",
                "text": redact_secrets(crit.text),
                "reason": f"proof is {crit.proof_kind}: — no "
                          "mechanical check covers this criterion; "
                          "it awaits human proof and must never be "
                          "reported as machine-verified",
            })

    claim_rows: list[dict] = []
    for claim in body_claims(item):
        matched = _match_criterion(claim, item)
        if matched is None:
            status = "uncovered"
            uncovered.append({
                "kind": "uncovered_claim",
                "text": redact_secrets(claim),
                "reason": "claimed in 'How we will know it works' "
                          "but no declared criterion (and so no "
                          "mapped check) covers it; the generic "
                          "acceptance command is not mapped to "
                          "this claim",
            })
        elif item.criteria[matched].is_mechanical:
            status = "covered"
        else:
            status = "human_proof_only"
        claim_rows.append({
            "text": redact_secrets(claim),
            "status": status,
            "matched_criterion": matched,
        })

    if not item.criteria and not claim_rows:
        uncovered.append({
            "kind": "no_criteria",
            "text": "no acceptance criteria declared",
            "reason": "the spec declares no criteria and no bullet "
                      "claims, so only the generic acceptance "
                      "command exists and no claim is mapped to a "
                      "check of its own; declare criteria with "
                      "named proofs",
        })

    covered = sum(1 for r in criteria_rows if r["status"] == "covered")
    return {
        "item_id": item.id,
        "title": redact_secrets(item.title),
        "provenance": {
            "basis": PROVENANCE,
            "spec_digest": spec_digest(item),
            "designed_from": list(DESIGNED_FROM),
            "diff_seen": False,
            "refused_inputs": list(_REFUSED_INPUTS),
        },
        "checks": checks,
        "criteria": criteria_rows,
        "body_claims": claim_rows,
        "uncovered": uncovered,
        "counts": {
            "checks": len(checks),
            "criteria": len(criteria_rows),
            "covered_criteria": covered,
            "uncovered": len(uncovered),
        },
        "verdict": "complete" if not uncovered else "gaps",
    }


def render_plan(plan: dict) -> str:
    """Human rendering of a blind check plan."""
    prov = plan["provenance"]
    lines = [
        f"blind check plan for {plan['item_id']}: {plan['title']}",
        f"provenance: {prov['basis']}",
        f"spec digest: {prov['spec_digest']}",
        f"designed from: {', '.join(prov['designed_from'])}",
        "",
        f"checks ({plan['counts']['checks']}, designed, none run):",
    ]
    for check in plan["checks"]:
        covers = (f" [covers criterion "
                  f"{', '.join(str(i + 1) for i in check['covers_criteria'])}]"
                  if check["covers_criteria"] else "")
        lines.append(f"  - {check['name']} ({check['kind']}, from "
                     f"{check['source_field']}){covers}: "
                     f"{check['command']}")
        lines.append(f"      expects: {check['expectation']}")
    if plan["criteria"]:
        lines += ["", "criteria:"]
        for row in plan["criteria"]:
            by = (f" by {', '.join(row['covered_by'])}"
                  if row["covered_by"] else "")
            lines.append(f"  - [{row['status']}] {row['text']} "
                         f"(proof: {row['proof_kind']}){by}")
    if plan["uncovered"]:
        lines += ["", f"uncovered ({len(plan['uncovered'])}):"]
        for gap in plan["uncovered"]:
            lines.append(f"  - [{gap['kind']}] {gap['text']}")
            lines.append(f"      {gap['reason']}")
    lines += ["",
              f"verdict: {plan['verdict']} — "
              f"{plan['counts']['covered_criteria']}/"
              f"{plan['counts']['criteria']} criteria covered by a "
              f"mapped mechanical check, "
              f"{plan['counts']['uncovered']} uncovered; advisory "
              "only, nothing run, no gate changed"]
    return "\n".join(lines)
