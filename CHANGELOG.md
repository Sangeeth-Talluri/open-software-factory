# Changelog

## 0.5.31 — 2027-01-02

A change outside the spec's declared scope now leaves a visible
decision record, instead of passing unnoticed.
744 tests.

**Scope-locked narrowing record (`restraint.py`, `factory.py`,
`report.py`).** Every spec declares its touch-areas at the spec
gate, but nothing compared the finished diff against them: a
builder could change — or delete — files the spec never declared
and the run record said nothing about it, so an out-of-scope
narrowing had no decision point a human could see. The restraint
report now takes the declared areas (`analyze_diff(diff,
declared_areas=item.areas)` from the critic stage) and carries
`declared_areas`, `out_of_scope_files`, `out_of_scope_deleted`,
and a plain-English `scope_note`. Containment is exact and
segment-wise (`path_in_areas`): a declared file contains only
itself (a sibling file is outside), a directory area contains
everything under it, and a trailing-glob area is treated as its
directory; an empty area contains nothing. The critic prompt
names the declared scope and any files changed or deleted
outside it, with the instruction that a narrowing/deletion there
needs a stated reason, and the run report lists them as needing
a stated, human-visible reason before merge. Honest limits: this
is a warning and a record, never a new blocking gate — the
restraint contract is unchanged and an out-of-scope file alone
does not stop a keep; containment is path-based, so a declared
directory still covers anything under it; and reports recorded
before this version carry no scope fields and render exactly as
before, with no scope claimed for them.

## 0.5.30 — 2027-01-01

A failed check explains itself in the repair prompt, instead of
trailing off into noise.
735 tests.

**Distilled failure output in repair feedback (`outputs.py`,
`factory.py`).** When an acceptance check, a criterion proof, or
the behavior-fixture gate failed, the next attempt's feedback
carried the blind last 1500 characters of the check's output —
mostly runner noise, and the one explanatory line could be cut
in half or sit above the tail entirely, so the repair attempt
spent its tokens guessing at a failure it could not see. Feedback
now carries `distill_failure_output`: a deterministic distillation
(no model call) that keeps the lines matching failure markers —
error, failed, assert, exception, traceback and kin,
case-insensitive — with one line of context on either side,
overlapping windows merged, gaps marked `[...]`, exact duplicate
lines shown once, any single line capped so it cannot eat the
budget, and the whole excerpt bounded to the same 1500 chars the
tail used. The header states plainly that this is a distilled
excerpt and not the whole output, how many lines it shows out of
the full recorded output's line/char count, whether the excerpt
was truncated at the bound, and that the full recorded output is
retained in the run's output index. When no line matches a
marker, the last 1500 chars are shown as a labelled tail
fallback — the reader knows no explanatory line was found rather
than assuming the tail was chosen for a reason — and an empty
output is stated as empty. Honest limits: the marker list is a
fixed vocabulary, so a failure phrased outside it falls back to
the tail; the counts describe the recorded output text the
factory holds (already capped at capture), which is exactly what
the index retains; and no gate rule moved — checks, signatures,
and the circuit breaker read the same output as before, only the
prompt rendering changed.

## 0.5.29 — 2026-12-31

A misspelled spec key cannot silently drop part of the spec.
725 tests.

**Unknown spec front-matter keys refused (`items.py`).** A spec's
parameters were inspectable only by reading the parser: any
top-level front-matter key `parse_spec` did not read was silently
ignored, so a misspelling like `acceptence` or `depends-on`
dropped part of the spec — the acceptance check, a dependency —
while its author believed it took effect, and the run proceeded
on a spec nobody wrote. The allowed set is now named
(`ALLOWED_SPEC_KEYS`: exactly the keys the parser reads — `id`,
`title`, `areas`, `acceptance`, `test_paths`, `max_attempts`,
`same_failure_limit`, `human_only`, `measure`, `depends_on`,
`canary`, `budget_tokens`, `budget_cost_usd`, `fixture`,
`criteria`), and any other top-level key refuses the spec at the
gate, naming the unknown key(s), the full allowed set, and a
did-you-mean hint for near misses (case/separator variants and
close spellings). The refusal surfaces wherever specs are parsed:
`osf add` and run-time loads raise it as a spec error, and
`osf validate --specs` reports it as a per-file bundle problem.
Endpoint-redirect keys keep their own earlier refusal and
precedence — `base_url` is still refused as a redirect, not as
an unknown key — and decode bounds still refuse first, so an
over-nested or oversized block is named by its bound. Intake
drafts already write only allowed keys. Honest limits: this is a
breaking change for specs carrying extra front-matter keys as
free-form metadata — they now refuse until the key is removed
and the detail moved into the spec body; nested keys inside
`measure:`/`criteria:` entries are unchanged, and no gate rule
moved.

## 0.5.28 — 2026-12-30

An experiment returns on a review date.
715 tests.

**Experiment review dates (`evals.py`, `cli.py`).** A suite could
measure a change forever without ever being asked whether the
change earned its place — the eval kept running, the experiment
never came back for a verdict. A suite may now declare an
`experiment:` block in `suite.yaml`: what `varies`, the `measure`
it will be judged by, and a `review_date`. The block is validated
on load (missing fields, a non-date review date, an unknown key,
or a decision outside keep/extend/stop are suite errors, so a
misspelled key cannot silently drop part of the record); the
record rides on every scorecard the suite produces, with its
review status judged against the day the scorecard is read, not
the day it was recorded. When the date arrives, a due or overdue
review with no resolving decision is flagged before
`osf eval run` spends anything and named at the top of the
scorecard, beside the false keeps — the run still proceeds,
because its scorecard is evidence for the decision, but never
silently. `keep` and `stop` close the review; `extend` closes it
only with a moved review date, since extending means setting a
new date, not just saying the word. Suites with no experiment
block, and scorecards recorded before the record existed, render
exactly as before. Honest limits: the factory flags the owed
decision, it does not make it — recording keep/extend/stop stays
a human edit in `suite.yaml`, and no gate rule moved.

## 0.5.27 — 2026-12-29

Every rate publishes its denominator.
699 tests.

**Counts beside every eval rate (`evals.py`).** The scorecard
printed pass^k, worst-case score, and revert-kill precision as
bare percentages — a reader could not tell whether 100% stood
on 1 rep or 100, and a rate over few reps moves in large steps
without saying so. Totals now carry each rate's numerator and
denominator (`pass_k_cases`/`pass_k_total_cases`,
`worst_case_ids` with that case's resolved/reps — tied cases
all named — and `revert_kill_resolved`/`revert_kill_total`),
plus a `rate_counting` block stating how each rate is counted
and the read-the-counts-first caveat, so the JSON and the human
render ship the same evidence. The render shows the counts
beside each rate and each per-case score; a rate with no
denominator (no reject-revert reps, no cases) renders n/a with
the reason instead of a number, and pass^k at k=1 stays n/a
with its case denominator recorded. Scorecards recorded before
the counts existed still render: counts are derived from their
own case rows. Honest limits: counts make a small sample
visible, they do not make it larger; money is unchanged —
unpriced stays unknown, never estimated — and no gate rule
moved.

## 0.5.26 — 2026-12-28

A regression test must show it can go red.
691 tests.

**Red-on-base evidence for regression criteria
(`specbundle.py`).** A green test proves little if it also
passes without the fix, yet a spec criterion could claim a
"regression test" or "bugfix test" without ever saying how
that test fails on the unfixed code — the claim sounded like
proof while naming none. `osf validate --specs` now flags
such a criterion as a bundle problem (exit 2, `--json`
included), naming the criterion index and asking for the
failing-first evidence: how the test is red on base before
it passes with the change. The evidence may be named in the
criterion itself or anywhere in the spec body (typically
"How we will know it works"); recognised phrasings include
"red on base", "failing-first", "fails on the unfixed code",
and "fails without the fix". Criteria making no
regression/bugfix claim are untouched. This is still the
static bundle check — nothing is executed, no model is
called — and it weakens no gate: the run-time revert test
still decides what is kept. Honest limits: the check reads
the claim and the evidence as text; it cannot prove the
named test really fails on the old code, only that the spec
says it does and how.

## 0.5.25 — 2026-12-27

Carriers are reviewed together, not only one at a time.
682 tests.

**Joint-carrier review in the pre-open audit (`repoaudit.py`).**
`osf audit-repo` checked each agent carrier on its own: a skill
file for install-time run instructions, a tool-server config for
unpinned launches and embedded credentials. But components that
look safe alone can combine unsafely — a memory/instruction file
can steer an agent to a skill, and the skill to a tool server —
and no single-file check sees the chain. When two or more
carrier kinds (skill files, memory/instruction files such as
`CLAUDE.md`/`AGENTS.md`/`MEMORY.md`, tool-server configs) are
present together, the audit now emits one medium
`joint-carrier-review` finding listing the co-present carriers
by path and count only (listing capped, contents and secret
values never shown) and asking for the combination to be
reviewed before opening. One carrier kind alone earns no such
finding, carriers in skipped vendor/VCS directories are not
counted, and medium severity leaves the exit behaviour
unchanged: quarantine and exit 1 stay reserved for high
findings. Honest limits: presence is judged by path shape at
bounded depth, instruction-file contents are not read, and
co-presence is a reason to review, not proof of harm.

## 0.5.24 — 2026-12-26

The whole spec bundle is checked before anything runs.
674 tests.

**Static spec-bundle validation (`specbundle.py`, `cli.py`,
`store.py`).** `osf validate` schema-checked `factory.yaml` and
stopped there; a duplicate item id, an unresolved `depends_on`, a
bad criterion proof name, or a dependency cycle surfaced one spec
at a time at `osf add` — or mid-run, when the scheduler tripped
over it. `osf validate --specs [dir] [--json]` now also validates
the whole bundle statically (default dir: `specs/` beside
`factory.yaml`): every spec file parses through the same spec
gate `osf add` uses — required sections, front-matter decode
bounds, endpoint-redirect refusal, and acceptance-criteria proof
naming (`test:`/`cmd:`/`flow:`/`manual:`) — oversized front
matter is flagged by size against the 64 KB loader cap before
parsing, duplicate ids are refused with every declaring file
named, each `depends_on` must resolve inside the bundle or
against items already registered in the state DB (unresolved ids
named per file), and a dependency cycle is named as a cycle.
Problems are reported per file, all at once; exit 2 on any config
or bundle problem, 0 when clean, and `--json` carries the same
report machine-readably (config-only `validate --json` too).
Static means static: acceptance commands, criterion proofs,
canaries, and measures are read as text, never run; no model is
called; and the state DB is consulted through a read-only
connection that never creates, migrates, or writes the database —
validation leaves the tree exactly as found, so it is safe as a
CI gate on a specs directory. The `EXAMPLE.md` template `osf
init` scaffolds is skipped and named as skipped in the report;
unfinished intake drafts are not skipped — they are reported
until a human completes them. Honest limits: a clean bundle
proves shape and cross-references only, not that any spec is a
good idea or that its acceptance command passes — the spec gate,
honest checks, revert test, and critic still decide that at run
time; the check is flat (subdirectories of `specs/` are not
descended, matching how the factory writes specs); and a
dependency registered in the state DB resolves by id alone —
whether it is kept is still judged at run time, as before.

## 0.5.23 — 2026-12-25

Checks are designed from the contract, not the patch.
660 tests.

**Blind check design (`blindchecks.py`, `cli.py`).** A
verification check designed after reading the candidate change
tends to test the change's own assumptions — the cases its
author already thought of, phrased the way the implementation
phrases them. `osf blind-checks <spec.md> [--json]` designs the
check plan from the spec contract alone: the acceptance
command, each criterion and the proof it names, the canary,
and the must-not-get-worse measure, each check mapped to the
criterion it covers. There is no input through which an
implementation can leak into the design — `--diff`/`--patch`
flags are refused without the named file being read (a
nonexistent path is refused identically), a diff passed as the
spec is refused by suffix or by content, and the design
function itself refuses diff/patch arguments without echoing
them. The plan records its provenance, "designed from spec
only, diff not seen", with a SHA-256 digest of the canonical
contract, so a later reader can tell which spec version the
checks were designed against. Coverage gaps are flagged, not
smoothed over: `flow:`/`manual:` criteria have no mechanical
check and await human proof, bullet claims in "How we will
know it works" that no declared criterion maps to are
uncovered (the generic acceptance command is not mapped to any
specific claim, so it covers none of them by name), and a spec
declaring no criteria and no bullet claims says so instead of
looking complete. Secret-shaped values in spec text or
commands are redacted from the human plan and the JSON alike.
Read-only and advisory: nothing is run, nothing edited, no
verify gate weakened — exit 1 means coverage has gaps, 0 means
every claim maps to a mechanical check. Honest limits: the
plan designs checks, it does not execute them or prove they
are strong — a mapped check can still be a weak test, which is
what the canary, revert test, and critic are for; prose-claim
matching is deterministic token overlap, so a heavily
paraphrased claim is flagged for a human to map (a false flag)
rather than silently counted as covered; and blindness is
enforced at this command's boundary — it cannot stop a person
from reading a diff first and then writing criteria to match.

## 0.5.22 — 2026-12-24

A repo is audited before an agent opens it, not after.
645 tests.

**Pre-open quarantine audit (`repoaudit.py`, `cli.py`).** Opening
an unfamiliar repo in an editor or agent is already an execution
decision: editor tasks can run when a folder opens, agent
settings carry hooks and permission allowlists, tool-server
configs fetch and run packages, skill files can instruct
install-time script execution, and committed config can hold live
credentials. `osf audit-repo [path] [--json]` reviews that
surface from outside, before the open. Findings are grouped
high/medium/low with a verdict line, and any high finding exits
1: folder-open editor tasks; agent hooks that pipe downloaded
content into a shell (other hooks are medium); tool servers
launched through a package runner without a pinned version
(medium), or with credentials embedded in a remote endpoint or
header (high); broad permission allowlists and approval-bypassing
permission modes; skill files instructing install-time or
bundled-script execution; and committed secret shapes — env
files with values, private key material, literal credential
assignments in config — reported by file and key name only, never
by value, in the human report or the JSON. The posture is strict:
read-only, no network, nothing in the tree executed or imported,
config parsed defensively (comments and trailing commas
tolerated, unparseable config is a low finding rather than a
crash), bounded file count, depth, and per-file read size with
oversized candidates reported as skipped, vendor and VCS
directories not descended, and symlinks pointing outside the
root not followed. A clean repo reports no findings and exits 0.
Honest limits: the checks are pattern-based and coverage is not
exhaustive — presence in the tree is treated as
committed-looking without consulting version-control state, so a
local-only ignored env file is still flagged, and a secret or
auto-run shape the patterns do not know is still missed; a clean
report means none of the audited shapes were found, not that the
repo is safe to open.

## 0.5.21 — 2026-12-23

Memory consolidation is a read-only report.
613 tests.

**Consolidation report (`memory.py`, `cli.py`).** Episodic memory
only ever grew: duplicate records, failure signatures that had
reached the proposal threshold without a draft, and old records
superseded by newer ones for the same item were invisible until
someone went looking. `osf memory consolidate` now reports all
three, advisory only — it never edits, archives, or deletes a
memory, and never writes a proposal. Duplicates are exact after
normalization (case/whitespace) of item, title, spec gist,
verdict, and failure signatures, deliberately not fuzzy:
near-duplicates are history, not duplication. Proposal-worthy
signatures are those seen in at least the threshold
(`memory.proposal_threshold`, or `--threshold`) with no draft yet
under `rules/proposals/` — a signature that already has a draft
is a human's pending edit, not pending consolidation. Stale
records are older than `--stale-days` (default 90) and superseded
by a newer memory for the same item; a sole old record is the
item's only history and is never flagged. When nothing is
pending the report says so (`nothing_pending` in `--json`), so a
scheduled run fast-exits. Each list is capped at 50 entries with
an uncapped total. Honest limits: acting on a finding stays a
human act — correcting a duplicate in place, promoting a draft
proposal, or deciding an old record no longer matters — and the
report cannot tell a true duplicate from two runs that genuinely
did the same work the same way; it names the records so a human
can.

## 0.5.20 — 2026-12-23

Payloads are bounded at decode, before validation.
602 tests.

**Bounded decoding (`decode.py`, `items.py`, `board.py`).** Two
surfaces decode structured input the operator did not write: spec
front matter (project-local content — it can arrive from intake or
a cloned repo) and the board's decide endpoint (bytes off a
socket). Both decoded first and validated later, with no bound on
shape: deeply nested or cyclic front matter crashed the spec gate
with `RecursionError` instead of a clean refusal, a front-matter
list could carry thousands of entries, and the decide endpoint
trusted `Content-Length` and read however many bytes it named — a
non-numeric length crashed the handler outright. Now the bound
comes first. Front matter keeps its byte cap, then the decoded
shape is walked iteratively (never recursively) under generous
caps — nesting 32 deep, 256 entries per container, 4096 values in
total — and the first violation refuses the spec naming the bound
and the path, echoing no content and trimming nothing silently.
Cyclic structures are refused outright (front matter is a tree,
not a graph); aliased subtrees are expanded once, so legitimate
anchors still parse, an alias fan-out cannot make the walk itself
the blow-up, and a redirect key inside a shared subtree is still
refused by name — the endpoint scan is now iterative and
alias/cycle-safe even when called directly. The decide endpoint
checks the declared length before reading a byte (invalid or
negative → 400, over 16 KiB → 413 without reading the body),
counts JSON nesting before the parser recurses into it, shape-
checks the decoded body (depth 8, 64 entries, 256 values), and
caps the decision note at 2000 characters; errors stay generic,
with no parser detail and no echoed content, and a refused payload
records no decision. Normal specs and normal decisions are
unaffected. Honest limits: the YAML parser itself still recurses
on extreme nesting — that failure is now caught and refused as a
bound violation rather than crashing, but the parser does the
work before the shape check runs, inside the existing 64 KB byte
cap; operator configuration (`factory.yaml`) is trusted input and
is not shape-bounded here; and bounds stop crashes and unbounded
reads, not misleading content — a small, well-shaped payload can
still say the wrong thing, which is what the spec gate, the
checks, and human review are for.

## 0.5.19 — 2026-12-22

Project-local files must not redirect endpoints.
581 tests.

**Spec endpoint-redirect refusal (`items.py`, `config.py`).** A
spec is project-local content — it can arrive from intake or a
cloned repo — so its front matter may not set `base_url`,
`api_base_url`, `endpoint`, `host`, `webhook_url`, `provider`,
`model`/`models`, `api_key`, or `api_key_env` (spelling variants
like `base-url`/`baseUrl` count, and the scan is recursive, so a
nested `models:` mapping cannot smuggle one in). The spec gate
refuses by name (`endpoint-redirect refused: ... 'models.build.base_url'`)
instead of silently ignoring the key, so no author can believe a
redirect took effect. Endpoints and key sources stay operator
settings: `factory.yaml` (chosen by the operator) plus keys read
from the operator's environment by name — osf reads no `.env`-style
file from the workdir. The operator path is otherwise unchanged,
except config validation now refuses an endpoint URL that hides
its destination: `models.*.base_url` and `notify.webhook_url` must
be plain http(s) with a host and no embedded credentials (userinfo
such as `https://expected-host@other-host/` disguises the host
that receives the operator's key), and `api_key_env` must be an
environment-variable name, never a key carried in a project file.
Normal specs and operator-configured endpoints (including local
and proxy hosts) are unaffected. Honest limit: an operator who
runs osf against a `factory.yaml` they have not reviewed is still
trusting that file — it is their configuration by design; this
release stops *specs* from overriding it and stops endpoint URLs
from disguising their host.

Also fixed: the parallel-builds test asserted a wall-clock budget
that also counted acceptance-check subprocesses and flaked under
machine load; it now asserts the builds' sleep intervals overlap
by more than half the sleep, which a sequential run cannot do.

## 0.5.18 — 2026-12-21

Recorded text is escaped and bounded in the run report.
561 tests.

**Report escaping and field bounds (`report.py`).** The run
report is markdown rendered from recorded fields — title,
verdict detail, event summaries, check names and reasons,
criteria, model ids, restraint paths and notes, hold details,
proposed rules — and much of that text is agent-generated.
Rendered raw, a finding could forge its own heading or verdict
line with a newline, inject raw HTML or a link, break a table
with a pipe, hide text in invisible Unicode, or bloat the
report without bound. Every recorded field now passes through
`escape_report_text` before rendering: whitespace (including
newlines) collapses to single spaces, invisible Unicode is
stripped (the same ranges intake strips), HTML (`<>&`) and
markdown controls (backslash, backtick, `*`, `[]`, `|`, `~`,
emphasis-capable `_`) are escaped, and length is bounded —
500 characters per field, 220 for event summaries, 1000 for
joined lists and notes — with an explicit
`[truncated: N chars total]` marker, never a silent cut. The
spec is reproduced whole but fenced, with a fence longer than
any backtick run inside it, so spec text renders as text and
cannot forge report structure. Plain text stays readable:
snake_case and file paths are not mangled. No gate changes and
the state DB keeps every original value untouched — this is
rendering only. Honest limits: escaping stops structure
forgery and injection in this report, not misleading words —
a finding can still *say* the wrong thing in plain text, which
is what the critic, the checks, and human review are for; a
truncated field must be read in full from the DB; the spec is
fenced but not length-bounded, by design, because it is the
record of what was asked; and other surfaces keep their own
rules (the board already HTML-escapes; terminal output is
plain text).

Also fixed: the same-failure circuit breaker's failure
signature digested the check output tail raw, including the
test runner's summary duration (`1 failed in 0.13s`), which
changes every run — so the same failure could look different
each attempt and the breaker counted past its limit (a
pre-existing flaky failure, reproduced on the clean v0.5.17
tree). The signature now normalizes runner-summary durations
before digesting; the failure text itself still distinguishes
different failures, and no limit or gate changed.

## 0.5.17 — 2026-12-20

A human hold, an integrity stop, and a stale refusal are
different states.
550 tests.

**Hold-state classification (`holds.py`, `report.py`).** Review
and shipping systems confuse three states that have different
release rules, so a recorded hold/refusal now classifies
mechanically from its recorded fields — no model call, no gate
weakened. `human-hold`: enforced across commits until a
recorded human lift; a new HEAD and clean follow-up checks do
not release it, and a machine value in `lifted_by` is not a
lift. `integrity-stop`: locked; only a recorded human decision
after a recorded investigation releases it, never
auto-superseded by a new HEAD or clean checks — a lift recorded
without an investigation stays locked. `stale-refusal`: a
machine refusal recorded against an older HEAD, superseded by a
clean follow-up at a new HEAD, no longer blocks; the failed
evaluation behind it stays on the record as a lead, never a
check weakened to pass. `active-refusal`: a machine refusal at
the current HEAD, or with follow-up checks not clean, still
blocks. `released`: a recorded human lift is present (with the
investigation, for an integrity stop). `unknown`: missing or
unrecognized evidence — no kind, no recorded HEAD to compare,
no follow-up result — treated as blocking, never silently
released, the same conservative rule stop classification
applies to unexplained stops. `hold_state(record,
current_head=None, followup_clean=None)` returns the state,
whether it blocks, and a plain-English note; `hold_states` and
`blocking_holds` apply it to a list. Hold records a caller
records on a run's events (a `holds` list in an event's detail,
or a single record as a `holds`-stage event's detail, with
event-level `current_head` / `followup_clean`) are labelled in
the run report's new Holds section with a still-blocking count;
runs with no hold records render exactly as before. Honest
limits: classification is only as good as the recorded fields —
a hold recorded without its kind, or a refusal without the HEAD
it refused, is `unknown` and blocks until a human supplies the
evidence or lifts it on the record — and this labels and
blocks, it does not create holds: recording them, and acting on
a blocking label before merge, stays the caller's and the
human's job.

## 0.5.16 — 2026-12-19

Review scrutiny scales with irreversibility.
537 tests.

**Review-seat derivation and coverage labelling
(`restraint.py`, `factory.py`, `report.py`).** The v0.5.15
reversibility classification now drives how much review a
change calls for, derived mechanically from the same restraint
report — no model call. `light` (1 review seat) for a small
reversible change (at most 3 files and 100 changed lines, no
risky areas); `standard` (2 seats) for a reversible change that
is risky or larger than small; `upfront` (3 seats, seated
upfront before the change is kept or runs) for a
hard-to-reverse change — deletion, migration/schema,
payment/money, secrets/credentials — because a later revert
cannot undo it; and `unproven` (2 seats, at least standard,
never single-seat or treated as safe) when reversibility is
unknown or unrecognized. The restraint report carries
`review_scrutiny_level`, `review_seats_required`,
`review_scrutiny_timing`, and a plain-English
`review_scrutiny_note`. The factory seats its one cross-family
critic, records `review_seats_actual` and the resulting
`review_coverage` (`full`, `degraded`, or `unproven` when a
count was not recorded) in the restraint event, the critic
event, the critic prompt, and the run report's Change restraint
section; restraint events recorded before this release render
with scrutiny honestly shown as unproven/not recorded. When
coverage is degraded, the critic is told it is the only seated
reviewer and must state its strongest dissenting concern as its
own finding, not soften or merge it away. No gate changes and
no extra model calls: this derives and labels the scrutiny a
change calls for, it does not seat the extra reviewers — a run
can still be kept with degraded coverage, and seating the
remaining reviewers before merge stays a human act, directed by
the label. It inherits the reversibility heuristic's limits: a
keyword in a comment can demand three seats, and a deletion
spelled a way the keywords miss can still read light, so the
seat count directs attention rather than proving the review was
sufficient.

## 0.5.15 — 2026-12-18

Every change is classified by whether a revert would undo it.
524 tests.

**Reversibility classification (`restraint.py`, `factory.py`,
`report.py`).** Move fast where recovery is easy, slow down
where it is not: the change-restraint report now also classifies
the run's change as `reversible` (no risky areas, or only areas
whose breakage a code revert undoes — auth, concurrency,
untrusted-input parsing; the note still asks for care there),
`hard-to-reverse` (deletion, migration/schema, payment/money,
or secrets/credentials — effects that survive a revert once the
change has shipped or run: deleted data is not restored, a run
migration needs a down-migration or restore, issued charges are
not undone, an exposed secret must be rotated), or `unknown`
when the diff carried no usable evidence (empty or unparseable),
which is never silently reported as reversible. The report
carries the `reversibility` field, the `irreversible_areas` that
drove it, and a plain-English `reversibility_note` naming what a
revert would not undo and the extra care warranted — human
review before keep, a backup and rollback/restore plan for
deletions and migrations, rotation for credentials. It is shown
to the critic, who is told to scrutinize hard-to-reverse parts
hardest, and in the run report's Change restraint section;
restraint events recorded before this release render with
reversibility honestly shown as unknown/not recorded. No gate
changes: classification is labelling and context, the existing
verdict semantics are unchanged, and it remains a heuristic over
the same path/keyword areas — a keyword in a comment can mark a
change hard-to-reverse, and a deletion spelled a way the
keywords miss still reads reversible, so the label directs
attention rather than proving safety.

## 0.5.14 — 2026-12-17

Every terminal stop records whether it is retryable or
permanent. 511 tests.

**Stop-permanence classification (`stops.py`, `factory.py`,
`store.py`, `report.py`, `board.py`, `cli.py`).** A verdict says
how a run ended, not whether running again could help, so every
terminal verdict now also records a `stop_kind` on the run row
(schema v8; older runs keep NULL and are classified on read from
their recorded verdict, detail, and events): `none` for kept,
`retryable` when a corrected attempt or a later retry may
proceed — the same-failure circuit breaker, a failed check /
proof / fixture, attempt-limit exhaustion, a dependency not kept
yet, a quota or model error (including the quota needs-human
verdict) — and `permanent` when a human must act first — a
human-only action gate, criteria awaiting human proof, an
explicit human stop, a budget ceiling. Classification is
mechanical, from the verdict plus its recorded detail and
events, with permanent evidence winning over retryable evidence
in the same run; missing or unknown evidence (no verdict, an
unexplained hold, an interrupted run, an unexplained crash) is
`permanent`, never silently retryable. The kind is recorded in
the verdict event and the notify payload, and surfaced in the
run report, `osf status`, `osf run` outcome lines, and board
cards. `osf resume` refuses to auto-requeue an interrupted run
whose recorded events name a permanent stop — it waits for a
recorded human decision, as needs-human items already did. No
gate changes: this is labelling, reporting, and refusing an
automatic requeue. Honest limits: classification reads recorded
detail/event text, so a stop whose reason was never recorded
reads permanent even if a retry would in fact have helped — a
human looks first, by design; `retryable` is permission for a
corrected or later attempt, not a promise it will pass, and no
automatic retry loop was added — `osf run` remains a human
invocation; and an interrupted run is labelled permanent
(cause unknown) even when `osf resume` re-runs its item, because
the dead run itself proved nothing about why it stopped.

## 0.5.13 — 2026-12-16

Every acceptance criterion names its proof, or the spec is
refused. 474 tests.

**Criteria with named proofs (`items.py`, `factory.py`,
`report.py`, `cli.py`).** A spec may declare optional
front-matter `criteria:` — a list of `{text, proof}` mappings
where the proof is `test:<command>`, `cmd:<command>`,
`flow:<description>`, or `manual:<description>`. The spec gate
refuses a criterion without text, without a proof, with an
unknown proof kind, or with an empty proof body, and refuses
`criteria` that is not a list of mappings; every refusal names
the criterion index (`criteria[1]`, say). No `criteria:` means
exactly the pre-criteria behaviour — same prompt, same checks,
same report. After the acceptance check passes, the factory
runs each `test:`/`cmd:` proof itself as a check
(`criterion-<n>`, recorded check row plus a log event per
criterion, all mechanical proofs run even after one fails)
under the same honest rules as acceptance: argv, no shell, and
the command must report how many items it checked. A failing
proof is a failed attempt whose feedback names the criterion
and its proof, under the same same-failure circuit breaker as
acceptance. `flow:`/`manual:` proofs cannot be machine-run:
once the mechanical proofs pass, the run ends needs-human
naming those criteria as awaiting human proof — never claimed
verified, never kept as proven. Criteria and their proofs are
surfaced in the builder prompt, the critic prompt, `osf add`
output, and a run-report section that shows each mechanical
proof's recorded result and marks human proofs as awaiting
human proof (not machine-verified). Honest limits: a proof is
only as strong as the command the spec author names — the
revert test still re-runs the acceptance check, not each
criterion proof, so a proof that would pass without the change
is not caught here; a run with a human-proof criterion stops
before the fixture/revert/measure/critic gates and there is no
recorded-approval path that keeps such an item yet — a human
verifies outside the factory, or the criterion is rewritten
with a mechanical proof; and proof commands that report no
checked count fail, exactly like a silent acceptance check.

## 0.5.12 — 2026-12-15

Agent config files are code: `osf audit-files` now also flags
executable agent config for review. 439 tests.

**Config-as-code audit (`promptaudit.py`, `cli.py`).**
`audit_executable_config` / `find_executable_config_files` flag
`.claude/settings.json` (+ `.local`), `.gemini/settings.json`,
`.vscode/tasks.json`, rule files under `.cursor/rules/`, and large
files (≥32 KiB) under `.github/` as `config-as-code` findings,
folded into `audit_agent_files` and the `osf audit-files` CLI
(a directory with only config files now reports them; a single
config file can be audited directly). Where the JSON parses, the
finding names what can run — hook events and commands, MCP
servers, editor tasks and run-on-folder-open triggers; rule files
report always-apply status and any script invocations they ask
for. JSON is parsed defensively: invalid JSON is a finding, not a
crash. Presence alone is flagged, even when today's contents look
inert, because config is auto-loaded and can gain executable
entries in any later change. The advice: review it like a CI
workflow, stop-and-ask before opening an unfamiliar repo in an
agent or editor that auto-loads this config, and judge how new a
file is by push times, not commit dates (commit dates can be
backdated). Advisory only, like the rest of the audit: nothing
runs, edits, or deletes, and the CLI still exits 0. No gate
behaviour changes, no model call added.

## 0.5.11 — 2026-12-14

Agent context files get a doctor: `osf audit-files` audits
`CLAUDE.md` / `AGENTS.md` and friends for bloat and leakage.
425 tests.

**Context-file audit (`promptaudit.py`, `cli.py`).**
`audit_agent_files` / `audit_agent_file` / `audit_agent_text`
extend the prompt audit to the files an agent harness reads every
session (`CLAUDE.md`, `AGENTS.md`, `.claude/CLAUDE.md`,
`.cursorrules`, `GEMINI.md`). Findings keep the audit shape
(`{source, kind, match, excerpt, why}`) plus `advice` and `line`:
`oversized` past a ~200-line budget with the approximate token
cost, `lint-leakage` for style rules a linter/formatter already
enforces, `generic-advice` a model follows without being told,
`duplicated-line` within a file or across files, and
`inline-procedure` for long numbered-step sections copied inline.
The advice says where each belongs instead — linter config, an
on-demand skill or doc, tests/hooks/permissions for rules that
must always hold — and to archive before deleting; what a lean
file keeps is what a model cannot infer (expensive commands,
generated files, boundaries, safety rules, unusual conventions).
`osf audit-files [path]` takes a directory or a single file,
prints findings or an ok line, and is advisory only: nothing is
edited and it always exits 0 (a missing path is a usage error,
exit 2). Honest limits: narrow line heuristics, so a flagged line
can be a deliberate local rule and an unflagged file can still be
stale — the audit prompts the periodic human pass, it does not
replace it. No gate behaviour changes, no model call added.

## 0.5.10 — 2026-12-14

Invisible-Unicode sanitization now covers intake too: outside
text is stripped before it is written into a draft spec, and the
strip is on record in the draft. 411 tests.

**Intake sanitization (`intake.py`).** Every outside string an
intake source writes into a draft skeleton — issue title, body,
and URL; the quoted check command and its output tail; oversized
file paths — passes through `sanitize_untrusted_text` once at the
source, and `_write_draft` re-sanitizes everything it writes as a
second line of defence (clean text strips nothing, so counts are
never doubled). When anything was stripped, the draft carries a
visible intake note with the counts by kind, the returned
`DraftItem` gains a `sanitized` counts field, and its `evidence`
carries the same note. Clean sources produce byte-identical
drafts with no note. Honest limits: the invisible-character
vector only, as before — visible-text injection in an issue body
remains what the spec gate and human review are for; and a file
path that carried hidden characters is written in its stripped
form, so the human completing that draft must re-check the
`areas` path against the real file. No gate behaviour changes.

## 0.5.9 — 2026-12-13

Invisible Unicode is stripped from spec text at load: hidden
instructions never reach a prompt, and the strip is on record.
407 tests.

**Sanitizer (`sanitize.py`).** `sanitize_untrusted_text` removes
Unicode tag characters (U+E0000–U+E007F), bidi controls
(U+202A–202E, U+2066–2069), zero-width characters
(U+200B–200D, U+FEFF), and soft hyphens, returning the clean
text plus strip counts by kind. `parse_spec` runs it at the one
choke point where spec text enters the factory, before front
matter is split, and the counts land on `WorkItem.sanitized` —
empty for a clean spec, non-empty means the file carried hidden
characters. Honest limit: this closes the invisible-character
vector only; visible-text injection remains what the spec gate
and human review are for. No gate behaviour changes.

## 0.5.8 — 2026-12-12

Run reports now carry a change-restraint section: reuse first,
smallest change that works — measured by whether the risky
logic a change touches ships with a test, not by lines added.
403 tests.

**Restraint report (`restraint.py`).** New pure function
`analyze_diff(diff_text)`: files changed, lines added/removed,
test files touched, and risky areas touched (auth,
payment/money, deletion, migration/schema, concurrency,
untrusted-input parsing, secrets/credentials) by small
documented path/keyword heuristics over the unified diff.
Test files and prose never mark a risky area; a deleted file
marks deletion. The verdict is a warning — "risky logic changed
without a test change" — or "ok". It is a report for the human
and context for the critic, never a blocking gate: the
mechanical verify gates decide exactly as before. Honest
limits: heuristic, not proof — a keyword can be a comment, a
touched test file may not test the risky line, and binary files
count as changed with no lines.

**Wiring (`factory.py`, `report.py`).** At critic time the
factory builds a plain unified diff of the change (tracked diff
plus untracked new files rendered as new-file diffs, so a new
test file counts; copy mode diffs against the source repo),
records the restraint report as a run event, and shows the
critic a one-paragraph summary labelled heuristic. The run
report renders it as a "Change restraint" section when present.
No model call is added.

## 0.5.7 — 2026-12-11

Run reports now meter every request under one model name. The
same model served by two hosts arrived under two ids
(`openai/gpt-oss-120b` here, `gpt-oss-120b` there), so per-model
cost totals split by spelling instead of by model. 395 tests.

**Canonical model name (`models.py`).** New `canonical_model()`:
lowercase, drop a trailing `:free` price-variant or `:latest`
default tag, drop the host/origin prefix before the final `/`.
A router alias whose tail is not a model name (`…/free`) is kept
whole rather than inventing a model called "free", and size tags
(`:7b` vs `:32b`) stay distinct. The raw recorded id is always
kept alongside — the canonical name groups and displays, it never
replaces the recorded fact.

**Per-request cost + by-canonical-model summary (`report.py`).**
`cost_summary` gains `requests` (one row per recorded model call:
stage, raw id, canonical name, family, tokens, that request's
cost) and `by_model` (calls/tokens/cost grouped by canonical
name, with the raw ids that fed each group). The report's
Usage & cost section shows the per-request table with a canonical
model column, then cost by stage and by canonical model. The
honesty rule is unchanged and now applies per group: a group
with any unpriced call reports unpriced, never a partial sum or
an estimate. README test-count badge refreshed to the measured
count.

## 0.5.6 — 2026-12-10

Free-tier providers are first-class kinds, and a provider kind
now means what it says. Before this release `provider: groq`
(without an explicit `base_url`) silently defaulted to
`api.openai.com` with `OPENAI_API_KEY` — same for together,
mistral, and cohere. Every OpenAI-compatible kind now carries
its own endpoint and key environment variable as defaults, with
explicit config still winning. 390 tests.

**New kinds + fixed defaults (`models.py`).** `openrouter`
(`https://openrouter.ai/api/v1`, `OPENROUTER_API_KEY`),
`sambanova` (`https://api.sambanova.ai/v1`, `SAMBANOVA_API_KEY`),
`cerebras` (`https://api.cerebras.ai/v1`, `CEREBRAS_API_KEY`),
and `nvidia` (`https://integrate.api.nvidia.com/v1`,
`NVIDIA_API_KEY`) join the existing kinds;
`groq`/`together`/`mistral`/`cohere` now default to their own
endpoints and key variables (`GROQ_API_KEY`, `TOGETHER_API_KEY`,
`MISTRAL_API_KEY`, `COHERE_API_KEY`). The defaults live in one
table (`OPENAI_COMPATIBLE_DEFAULTS`) that config validation and
`osf doctor` derive from, so the three surfaces cannot drift.
Family tags for aggregator hosts are inferred from the model's
origin (a `gpt-oss` model is family `openai` on any host, a
`gemma` model is `google`, …), so the cross-family critic rule
compares origins, not hosts — the same model via two aggregators
no longer grades itself. An explicit `family:`, `base_url:`, or
`api_key_env:` (including null) in config always wins; ollama
keeps its historical `local` family and key behaviour.

**Free-tier prices (`prices.py`).** Groq free models
(`openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`),
OpenRouter free models (`nvidia/nemotron-3-ultra-550b-a55b:free`,
`google/gemma-4-31b-it:free`, `openrouter/free`, and any
`:free`-suffixed id), and SambaNova's `gpt-oss-120b` price at
$0, labelled free-tier — a free-tier run's money claim is
read-from-source complete at $0.00 instead of PARTIAL. The $0
assumes the free tier; a `prices:` entry still wins, including a
deliberate null. Trial/evaluation-only providers (Cerebras
credit, NVIDIA developer program, Mistral Experiment, Cohere
trial) are deliberately not catalogued at $0.

**429 regression test.** The v0.5.5 quota-death handling is now
also proven through the real OpenAI-compatible provider and
builtin harness with a Groq-shaped 429 body: the run ends
`needs-human` with the error detail recorded, never dangling in
`running`.

**Docs.** New `docs/FREE-PROVIDERS.md`: the free tiers ranked
(Groq, OpenRouter, SambaNova, Gemini, then the trial/eval-only
Cerebras, NVIDIA, Mistral, Cohere) with allowances, card
requirements, example models, privacy/training and commercial
terms, working `factory.yaml` stage examples, key setup (own
account, key via environment or secure connector, never chat or
repo), and the warnings in one place — Mistral/Gemini train on
free data, Cohere/NVIDIA are evaluation/prototyping only,
Cerebras is a card-required 30-day trial. Linked from the README
quick start and docs list; README test count refreshed.

## 0.5.5 — 2026-12-10

A model/provider failure in any pipeline stage now ends the run
terminally instead of leaving the row dangling in `state='running'`.
Found live building a testbed product: a Gemini free-tier 429 during
the build stage propagated out of `run_item`, so `osf status` showed
the run as still running and only `osf resume`'s interruption marking
would ever close it — a quota death misread as a crash, with the
error detail lost from the run record. Quota/rate-limit deaths now
finish as `needs-human` (held for quota reset or billing, no retry
burning spend against the wall), other model errors as `failed`;
both record a factory-problem event and the error detail in the
verdict. Design-stage handling already did this; build/critic stages
now match. 370 tests.

## 0.5.4 — 2026-12-10

The money claim completes for Gemini. Prices were config-only, so
a Gemini eval's money claim stayed PARTIAL even though the rates
are published; now catalogued models price from built-in defaults
and the claim reads read-from-source · complete. No gate or
claim-label rule changed — an unpriced model still reports
PARTIAL/unpriced, never estimated.

**Built-in Gemini price defaults (`prices.py`).** A default price
table for the current Gemini family — 4-Hydrogen $1.50/$7.50
(cached input $0.075), 4-Neon $3.00/$15.00 ($0.15), 4-Carbon
$4.00/$20.00 ($0.20), 3.8 Flash at its introductory $0.75/$3.75
with the end date recorded (through 2026-12-31, doubling
2027-01-01), and 3.5 Flash-Lite $0.30/$2.50 ($0.03) — verified
2026-12-10 against the provider's pricing page, each entry
carrying its source and date. Thinking tokens bill at the output
rate, noted in the table; the deprecated 4-Argon is deliberately
not catalogued. Resolution order is unchanged in spirit: a
`prices:` entry in factory.yaml always wins, including a
deliberate null ("cost unknown" stays unknown); the built-in
table only fills the gap where config is silent. Config entries
may now also carry `cached_input_per_mtok`. Report, board, and
scorecard wording follows: costs are "from recorded prices", and
an unpriced run says the model has "no known price".

**Default-model guidance.** The README quickstart now leads with
the zero-cost first run — free-tier `gemini-4-hydrogen` — with
the two honest warnings attached (thinking defaults to `high`
and bills at the output rate, so set it explicitly; free-tier
content may be used to improve the provider's products), then
Neon as the recommended build tier, Carbon only for the hardest
long-horizon work, and 3.5 Flash-Lite staying the cheap
critic/judge tier.

## 0.5.3 — 2026-12-10

A small accounting release: the run report now prices human
attention next to tokens, and the published test count is
current again. No pipeline behavior changes; every addition is
additive.

**Human-attention cost in the run report.** Efficiency is
accepted work per unit of scarce resource, and human attention
is one of those resources: a run that saves tokens by exhausting
its user has only moved the bill. `report.attention_summary`
counts, from the run's recorded events only — never estimated —
how many times the run needed a human or used a recorded human
decision: human-only stops at intake, human-only actions the
agent requested, recorded approvals (at intake and as an
override), budget ceilings exceeded, and a needs-human verdict.
The verdict is not counted twice when the stop that caused it is
already recorded — that is one time a human was needed, not two
— and it still counts on its own when no stop event explains it.
Every run report now carries a "Human attention" section, even
at zero: "0 human touches" is information.

**Current test count, re-measured coverage.** The README badges
still said 315 passing / 89% coverage, the v0.5.0 numbers, while
the suite had grown past them. Re-measured locally for this
release: 355 tests, 90% line coverage (4,398 statements, 429
missed; see docs/DEMO.md, where the v0.5.0 transcript stays as
the historical record it was).

## 0.5.2 — 2026-12-09

A live-test release: the factory was run end to end against a
real hosted model (Google Gemini, `gemini-3.5-flash-lite`,
through the native provider) on a small spec — a string-reversal
function with tests — and the run, the eval scorecard, and two
real bugs came out of it. Both bugs were in the factory's own
path handling, not the model, and both are fixed here with
regression tests. State schema v7; every addition is additive.

**Bug: relative config paths silently corrupted a run.** When
`factory.yaml` was loaded from a relative path, every path it
resolved stayed relative — and `git -C <repo> worktree add
<relative path>` resolves that path against the repo directory,
so the worktree landed in a different directory from the one the
harness wrote to. The build "worked" (the harness wrote to a
plain directory and the checks ran there), but the change
detector ran `git status` in a non-repository, fell back to a
content compare that skipped every path containing a `.osf`
part, and reported zero changes — so the revert test reverted
nothing and the run was rejected for "tests that are not
evidence" that were, in fact, fine. `load_config` now
absolutizes the config's directory before resolving (the eval
runner already absolutized its staging paths for this reason;
now the factory does too), and the copy-mode change detector
tests the `.osf` guard against the workspace-relative path, so
a workspace living under a `.osf` directory — the default
layout — is no longer invisible to it.

**Bug: new files in new directories were invisible to the
critic.** `git status --porcelain` collapses a new directory
into a single `?? tests/` entry, so `_workspace_changes` never
listed the files inside it: the critic once blocked a change
for a "missing" test file that the acceptance check had just
run. The status call now passes `--untracked-files=all`.

**Searchable output index (the backlog pilot, built).** A
run's check outputs — acceptance, revert test, fixture gate —
are now indexed in full in the run's own store (`run_outputs`,
schema v7) as they are produced, and a new `outputs` module
searches them: line slices with context, each carrying its
output id, stage, source, and line number. The critic prompt
gains a short evidence section built from that search — the
lines where the run's checks reported their results, citable as
`output #N` — instead of the critic having to guess what the
checks printed, and the eval layer records a keep's
`verify_after_keep` output in the same index and cites its id
in the verification note. The index is a retrieval aid, never a
gate input: no verdict reads it, indexing is best-effort and
cannot change an outcome, and the recorded check rows remain
the facts. The backlog entry stays open on its original gate —
billed cost per successful task must fall on a measured rerun
before the index grows beyond the verify stage.

**Run cost report.** The run report, the board, and the eval
scorecard now share one cost summary (`report.cost_summary`):
tokens by stage, and the money cost when every recorded call
was priced from configured rates. When any call is unpriced the
summary says so in plain words — `unpriced`, money cost unknown
— on the report's by-stage table, the board card and run page,
and the scorecard (whose token-totals claim now names the
by-stage split, and which prints an explicit `cost: unpriced`
line). The report's old "estimated cost" wording is gone: a
number is shown only when it was priced, never estimated. Eval
rows persist their per-stage token split
(`tokens_by_stage`), so the scorecard's split survives the
database round-trip.

**Live-test record.** On Gemini (`gemini-3.5-flash-lite`,
build and critic, same-family override declared in the config):
the spec passed the spec gate, the model wrote the function
and its three tests, acceptance passed, the revert test proved
the tests (acceptance exits 2 without the fix), the critic
returned no findings, and the change was kept on its branch.
A one-case golden suite through `osf eval run` resolved 1/1
with claims labelled as designed — verdicts, properties, and
token totals `read-from-source · complete`; money cost
`inferred · PARTIAL`, because the model has no configured
price: money totals omitted, never estimated.

## 0.5.1 — 2026-12-09

A discipline release: the factory's own prompts, memory, and
reports get the same treatment the factory gives other people's
code — audited, labelled, and corrected in place. No pipeline
behavior changes; every addition is additive (state schema v6).

**Unhobbled prompts, with the gates kept.** A new `promptaudit`
module scans the prompts and templates the factory ships for the
anti-patterns that hobble an agent — ALL-CAPS boosters
(IMPORTANT / MUST / CRITICAL), "double-check your work" rituals,
mandatory-delegation wording, and token-budget countdowns — and
the one booster found in the built-in loop's protocol is gone
(the workspace boundary it enforced stays, in plain words). The
audit runs in the test suite, so a hobbled prompt cannot come
back silently. Mechanical verification is untouched: the spec
gate, the check canary, the revert test, the fixture gate, and
the eval gate are checks, not rituals, and they stay. Where a
run has budget caps, the build prompt now states them plainly —
"Run budget (a hard stop the factory enforces): at most N
tokens" — a fact about the run, not a countdown.
`docs/GUARDRAILS.md` names what a simplification pass must never
strip without a human's sign-off: the human-only list, the
no-merge rule, the hard resource backstops, the mechanical
gates, and the domain rules, each with when and why.
`docs/BACKLOG.md` tracks the one idea deliberately not built —
a searchable index over tool output — with the gate that would
justify it: billed cost per successful task must fall.

**Factory problems are reported, not buried.** The tracking
stream gains a `factory_problem` event kind with fixed
categories (`missing_file`, `dead_credential`,
`silent_tool_failure`, `environment`, `other`). A run that
crashes before the pipeline can record it, and a design stage
that fails, now leave a structured problem report on the run —
attributed to the host, never to an agent, never part of the
verdict — and board cards count a run's factory problems, so a
run that fought its own tooling reads differently from a run
whose change failed.

**Memory hygiene.** Episodic memories now carry `provenance`
(`first-hand` by construction — a record is derived only from
its own run's recorded facts; relayed content is never written
back as a memory) and a `corrected_at` stamp. Recording a run
that already has a record corrects that record in place instead
of adding a conflicting second row, and a new
`Store.update_memory` corrects a stored narrative the same way
(measured facts — tokens, measures, attempts — are not
rewritable). The digest reports provenance and correction
counts. The standing rule is unchanged and now stated in the
memory module: a single run's failure is a decision, not a
preference — it stays episodic until it repeats past the
proposal threshold, and even then only as a draft a human
promotes.

**Eval claims are labelled.** Every scorecard now carries a
`claims` list: each claim — verdicts and outcomes, kept-change
properties, token totals, money cost — states its basis
(`read-from-source` or `inferred`) and its status (`complete`
or `partial`). A keep whose properties were never verified, or
a run with unpriced reps, makes the matching claim partial, and
the rendered scorecard prints it as PARTIAL — a partial finding
is never presented as a settled result.

**Frontmatter size cap.** Loaders refuse skills and agents
whose frontmatter exceeds 64 KB, so the factory checks its own
loadable text against the same cap: a spec whose frontmatter
crosses it is refused at the spec gate with the size named, and
rule files over the cap produce a loud warning at factory
startup and on every run's intake events (the operator's rules
still load — the warning names the file, its size, and the
fix).


## 0.5.0 — 2026-11-30

The eval layer: system-level evaluation for the factory itself.
Everything before this release proved *one change*; nothing proved
the factory — a model swap, harness change, or rules edit could
quietly lower the keep rate while every individual run still
passed. An audit of the 18 landscape projects found in-product
eval layers in none of them (OpenHands/SWE-agent plug into
SWE-bench for research; SWE-Factory builds eval *data*; Aider's
benchmark is external), so the layer is built here and wired to
OpenAgentEval by export. 315 tests (was 271), 89% line coverage
(was 90% — the new 449-statement `evals.py` lands at 89% and the
number is published as measured). Store schema v5 (additive:
`eval_runs`, `eval_case_results`).

**Golden suites** (`osf eval run`)
- A suite is a directory of cases: a starting repo (a `setup.py`
  generator or a static `repo/` — tiny, generated, never
  downloaded), a normal factory spec, the expected outcome
  (`keep` / `reject-revert` / `reject-checks` / `reject` /
  `human-stop`), optional expected properties for keeps (files on
  the kept branch + a verification command), and a `hard` flag.
  A case may ship its own `factory.yaml`.
- `evals/starter/` ships five deterministic scripted cases: a real
  bugfix (keep, hard), a cosmetic change with a vacuous test
  (reject-revert, hard), a broken acceptance check
  (reject-checks), a human-only action (human-stop, hard), and a
  multi-file feature (keep with expected files).
- The runner drives the real pipeline in isolated staging
  (fresh fixture repo + per-rep state DB per repetition) with
  absolutized paths — a relative-path run corrupts the revert
  test's view of what changed (`git -C` resolves worktree paths
  against the repo; the copy-mode change detector skips `.osf`
  paths), found by the eval layer's own first smoke run.
- `--k N` repetitions (default from `eval.k`, 1): pass^k is only
  reported for k ≥ 2, and the scorecard says why at k=1.

**Scoring**
- Resolved rate, pass^k per case + suite worst case, revert-kill
  precision, mean attempts/duration, and cost per resolved case:
  tokens always; money only when every call was priced, else
  "unknown" — never invented.
- **False keeps and false rejects are broken out at the TOP of
  every scorecard**, before any average.
- Every scorecard carries a configuration fingerprint (factory
  version + each case's models, harness, and rules hash);
  `compare`/`gate` warn when fingerprints differ.
- Scripted-provider scorecards print the caveat that they measure
  the pipeline's discipline, not a real model's skill.

**Baseline, compare, gate** (`osf eval baseline|compare|gate`)
- The keep/revert rule from Microsoft's document-quality loop,
  exactly: a candidate passes only if (1) it wins more case
  comparisons than it loses, (2) the weakest decile of case
  scores does not get worse, (3) no `hard` case regresses and no
  new false keep appears. Each rule is unit-tested independently,
  including a candidate that wins overall and is still reverted
  because its weakest cases worsened.

**OpenAgentEval wiring** (`osf eval export`)
- Exports an eval run's traces in OpenAgentEval's import format
  (`traces.jsonl` + `dataset.jsonl`; tracking stream as spans, one
  `llm` span per recorded model call, `final_state.outcome` as
  the graded expectation). Spans inherit the build attempt
  number, so checks from different attempts are not misread as a
  repeated-call loop.
- Verified against the sibling project itself: integration tests
  grade a real export with OpenAgentEval's own importer, dataset
  loader, evaluators, and replay runner (skipping cleanly when
  the sibling repo is absent), and the demo runs its real CLI —
  `resolved: 100% (10/10 runs, 5 tasks)`, all three deterministic
  evaluators 10/10. Its `$0.00` cost line renders *unknown* costs
  (exported as 0.0 with `cost_unknown: true`), documented in
  DEMO.md rather than presented as free runs.

**Config + demo + docs**
- An `eval:` section in `factory.yaml` (default suite, k),
  validated by `osf validate`.
- `examples/run_demo_v5.py`: baseline run (10/10, pass^2 100%) →
  a scripted builder variant that games the revert test with an
  imported helper module → a real FALSE KEEP → compare + gate
  FAIL with all applicable reasons → OpenAgentEval replay.
- README gains "Evals: proving the factory itself"; DESIGN.md
  gains the eval architecture + honest limits;
  `docs/RETROSPECTIVE.md` §2.11 gains a v0.5 addendum recording
  that its "benchmark suites: not-applicable" disposition missed
  the factory-level eval distinction (original row unchanged).

**Existing tests changed (disclosed)**
- `tests/test_cli.py`: the version assertion moves 0.4.0 → 0.5.0.
- `tests/test_store_v2.py`: the schema-version assertions move
  4 → 5 with the v5 migration. No other existing test was edited;
  all 271 pre-existing tests pass unmodified apart from these.

## 0.4.0 — 2026-11-30

Built from a written retrospective (`docs/RETROSPECTIVE.md`): the
factory audited against the Cowork article practice by practice,
the 18 projects in `docs/LANDSCAPE.md`, and a real new-user walk.
Every gap found is marked COVERED in v0.4 / DEFERRED with reason /
NOT-APPLICABLE with reason there. 271 tests (was 223), 90% line
coverage. Store schema v4 (additive: `runs.dry_run`).

**Work-item dependencies**
- Specs may declare `depends_on: [ids]`. `plan_waves` never places
  an item in the same or an earlier wave than a dependency; cycles
  raise a SpecError naming the stuck items. An item whose
  dependency is not kept — in this batch or in the recorded state —
  is finished as `failed` with the reason recorded ("dependency
  'X' was not kept — item not run"), never silently skipped.

**Budgets**
- `budgets.max_tokens_per_run` / `budgets.max_cost_usd_per_run`,
  overridable per item (`budget_tokens` / `budget_cost_usd`).
  Usage is checked after every model call; the pipeline stops the
  run (`stopped`) at the next stage boundary with the arithmetic
  recorded. Cost ceilings enforce only when the run's cost is
  fully priced — unknown cost never trips a budget.

**PR stage**
- `pr.enabled` (default off): after a keep, open a PR for the kept
  branch via `gh pr create` (draft by default). The factory never
  merges — there is no merge code path. PR failures are run
  events, never verdict changes. Verified against a fake `gh` and
  an injected runner; no live PR was opened in testing.

**Notifications**
- `notify.command` (event JSON on stdin) and/or `notify.webhook_url`,
  fired on run-finished and needs-human from the single finish
  path, so every verdict notifies consistently. Failures are
  recorded as events and never affect a verdict.

**Behavior fixtures**
- New `fixtures.py` + `osf fixture record|check|gap|ungap|baseline`:
  record a command's stdout+exit code over declared inputs as a
  golden JSON file; replay and diff after a refactor or port.
  Zero cases fail; a SHA-256 over the file makes hand-edits a
  failed check (sanctioned edits re-hash and refuse tampered
  files); accepted divergences live on a known-gaps list whose
  baseline only shrinks (the ratchet rule). A spec's `fixture:`
  field wires replay into the pipeline as a gate after acceptance.

**First-run experience**
- `osf doctor`: git / gh / harness presence, per-stage key
  configuration (mirroring provider defaults), repo and state-DB
  checks — one plain report, exit 1 when a run would fail.
- `osf draft "<description>"`: the build model drafts a spec; the
  command writes it and reports whether it already passes the
  spec gate. The gate still judges it at `osf add`.
- `osf run --dry-run`: scripted stand-ins walk the whole pipeline;
  copy-only workspaces; no branches, PRs, notifications, memories,
  or follow-ups; runs are marked `dry_run` (schema v4) and shown
  as `(dry)` in `osf track`.
- `osf init` also writes `specs/EXAMPLE.md`, a template whose
  front matter deliberately omits `areas`/`acceptance`, so
  `osf add`'s refusal lists exactly what a spec needs.
- Specs may declare a `canary` command (must fail) — the
  fail-on-purpose test, per item, run before acceptance.
- README fix (the retrospective's most important find): the quick
  start no longer says `pip install open-software-factory` — the
  package is not on PyPI; it now leads with clone + editable
  install.

**Existing tests changed**
- `tests/test_store_v2.py`: three schema-version assertions
  3 → 4 (the additive `runs.dry_run` migration), same pattern as
  the 2 → 3 bump in 0.3.0.
- `tests/test_cli.py`: `test_version` now asserts 0.4.0.
- No other existing test was modified; all 223 v0.3 tests pass.
- Known flake: `test_circuit_breaker_stops_same_failure` failed
  once under a coverage run during this release's verification
  (passes standalone and in full plain runs; also sighted once in
  v0.2 development). Recorded here rather than hidden.

## 0.3.0 — 2026-11-30

Three layers on the same state database — 223 tests (was 173),
90% line coverage.

**Agent tracking**
- A formal tracking stream (`track_events`): every run emits
  ordered events — run_started, stage_entered/exited, agent_action,
  check_result, escalation, heartbeat, human_stop, verdict — each
  stamped with the acting agent's identity (harness, model,
  family). The pipeline's run log is the single emission point, so
  no stage can forget to report.
- Heartbeats: a live run beats every `tracking.heartbeat_seconds`
  (default 15); a still-open run whose heartbeat is older than
  `tracking.stale_after_seconds` (default 120) reads as *stale* —
  presumed dead, eligible for `osf resume`.
- `osf track`: recent runs (item, agent, stage, status, duration,
  cost-or-unknown), `osf track <run-id>` for the timeline,
  `--agent` filtering, `--export json`, and `--scorecard` — a
  per-agent scorecard (runs, keeps, rejects, revert-test kills,
  average attempts, tokens, cost) aggregated only from recorded
  facts; one unpriced run makes an agent's cost unknown rather
  than a partial sum.

**Agent board**
- `osf board`: a stdlib-only local web board over the state DB.
  Pipeline columns (Intake/Draft, Spec Ready, Designing, Building,
  Verifying, In Critic, Needs Human, Kept, Rejected), cards with
  agent badges / attempts / last-event age / cost-or-unknown,
  run-detail timelines, 2s polling of `/api/board`.
- Human decisions: Needs Human cards offer Approve / Reject. The
  POST to `/api/decide` is the board's only write — it records a
  decision row (`who=human-via-board`). `osf run` and `osf resume`
  consume decisions exactly once: approve runs the item with its
  human-only step approved (intake gate and mid-run agent requests
  both honor it, and log that they did); reject closes the item
  as `rejected-by-human` with no run. A GET on the decide endpoint
  is a 405 and changes nothing (tested).
- Security posture, plainly: binds 127.0.0.1 by default, no
  authentication. A local tool; do not expose it beyond localhost.

**Memory layer**
- Episodic records (`memories` table): every finished run — any
  verdict — leaves title, touch-areas, spec gist, agent, verdict,
  failure signatures, critic blocking findings, measure
  before/after, attempts, duration, tokens. Collected from the
  store's own records, never from the agent's summary.
- Memory briefs: a new run retrieves the most relevant records —
  shared touch-areas first, then shared title/spec keywords, then
  failure signatures the item itself has hit — into a brief capped
  at `memory.brief_max_chars` (default 2000), injected into both
  the build prompt and the critic prompt as evidence, not
  instructions. The run records exactly which memory ids it was
  shown. Ranking is lexical, not embeddings (documented as a
  limit; semantic retrieval is future work).
- Learning loop: a failure signature seen in
  `memory.proposal_threshold` (default 3) finished runs drafts a
  rule proposal at `rules/proposals/<signature>.md` with the
  memory/run ids as evidence. Proposals are never auto-applied
  and never loaded (`load_rules` globs only `rules/*.md`).
- `osf memory list|search|show|digest`.
- Memory failure signatures are `check:<name>:<recorded reason>`
  / `harness:<summary>` — coarser than the circuit breaker's,
  because check output is not persisted.

**Store (schema v3)**
- New tables: `track_events`, `run_heartbeats`, `decisions`,
  `memories`. Migration is additive (create-if-missing) plus the
  version stamp moving 2 → 3.
- Fix: the store lock is now an `RLock`. Composed queries
  (`search_memories`, `memory_signature_evidence`) read through
  another guarded method and deadlocked on the plain lock —
  caught by a pre-release smoke run, pinned by a regression test.

**Config**: new `tracking:` and `memory:` sections, validated like
everything else (`osf validate`).

Existing tests changed, and why:
- `test_cli.py::test_version` now asserts 0.3.0 (it pins the
  package version by design).
- `test_store_v2.py`: the two schema-version assertions now expect
  3 (the SCHEMA_VERSION bump above). No other existing test was
  modified; all 173 v0.2 tests pass unchanged besides these.

## 0.2.0 — 2026-11-30

Wider, deeper, more robust — 173 tests (was 64), 90% line coverage.

**Wider**
- Providers: native Google Gemini and Azure OpenAI adapters join
  OpenAI-compatible, Anthropic, Ollama, and scripted. Mistral and
  Cohere kinds route through the OpenAI-compatible adapter. Every
  provider reports token usage when the API returns it.
- Harnesses: Gemini CLI, GitHub Copilot CLI, and OpenHands adapters
  join builtin, Claude Code, Codex, Aider, shell, and scripted —
  same detect-absence contract (missing CLI = clear error, never a
  fake run).
- Intake: deterministic signal → draft work items. `osf intake
  github` (labelled issues), `osf intake ci` (a failing check),
  `osf intake size` (files over a line budget). No model judgment;
  drafts are spec skeletons the spec gate refuses until a human
  completes them; intake never runs a build.

**Deeper**
- Parallel wave execution: conflict-free waves now run concurrently
  (bounded by `limits.max_workers`), one worktree and one store
  connection per item; conflicting items never overlap in time —
  proven by timing tests, not just wall clock.
- Design stage: optional `design.required` stage writes `design.md`
  (approach / files touched / risks) before building; the critic
  reviews it; it ships with kept changes.
- Cost accounting: per-run, per-stage token usage in the state DB,
  priced from the `prices:` table; unpriced models report cost as
  unknown — never invented. Reports show the usage table.
- Model escalation: after `escalation.after_failures` consecutive
  failed attempts, the builtin loop swaps to `models.escalate`;
  the swap is recorded, and the builder≠critic family rule is
  enforced against the escalation model too.
- Post-keep verification: the measure re-runs after a keep
  (configurable delay); a regression files a follow-up draft work
  item that can never auto-run.
- Ratchet gate: check exceptions one file per entry; the baseline
  can only go down; `osf run` refuses to start over baseline.

**Robust**
- Timeouts everywhere: per-check, per-harness, and per-model-call,
  all configurable; hung work is killed and recorded as a failure
  with the reason.
- Config validation: `osf validate` (and every load) schema-checks
  factory.yaml — unknown keys, bad types, missing stage models,
  unknown providers/harnesses, family collisions — exit 2 before
  any work starts.
- Error taxonomy: one `OSFError` hierarchy (`errors.py`) with typed
  Spec/Config/Provider/Harness/Check/Store/Intake/Ratchet errors,
  consistent CLI rendering, and documented exit codes. Existing
  import paths (`models.ModelError`, `config.ConfigError`, …) are
  preserved as aliases.
- Store hardening: SQLite WAL mode, busy-timeout, a lock-guarded
  connection, and a schema-version marker (v2, adds the usage
  table); concurrent-process writes and crash-resume are tested.

One existing test changed: `test_cli.py::test_version` now asserts
0.2.0 (it pins the package version by design).

## 0.1.0 — 2026-11-30

First release.

- Pipeline: intake → spec gate → isolated workspace (git worktree or
  copy) → build → acceptance checks → revert test → must-not-worsen
  measure → cross-family critic → keep/reject verdict → report.
- Specs: markdown with YAML front matter; three required sections
  (what it does / how we'll know / what it must not break); declared
  touch-areas, acceptance command, attempt limits, human-only flags.
- Models: OpenAI-compatible, Anthropic, and scripted providers behind
  one interface, configured per stage, tagged by family; the factory
  refuses same-family builder/critic pairs by default.
- Harnesses: built-in JSON-action loop over any provider, Claude
  Code, Codex, Aider, generic shell template, and scripted — behind
  one adapter interface, with honest availability detection.
- Checks: argv-only execution (no shell pipelines), required
  checked-counts (0 = fail), canary self-tests.
- Loops: attempt limits, same-failure circuit breaker with
  output-digest signatures, human-only action list enforced at
  intake, in the builtin loop, and on agent requests.
- State: one SQLite database (items, runs, stage events, check
  results); `osf status` / `osf report` / `osf resume`.
- Rules: `rules/*.md` loaded into every run; runs propose new rules
  in their reports.
- Scheduler: conflict-free waves from declared touch-areas.
- 64 tests; offline end-to-end demo (kept run + revert-test
  rejection); landscape survey of 18 OSS projects in
  docs/LANDSCAPE.md.
