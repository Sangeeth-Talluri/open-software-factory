"""Pre-open repo quarantine audit: look before an agent opens it.

A freshly obtained repository is not inert. Editor task files can
run commands when a folder opens, agent settings can carry hooks
and broad permission allowlists, tool-server configs can fetch and
run unpinned packages, skill files can instruct an agent to execute
bundled scripts at install time, and committed config can carry
live credentials. Carriers that look safe one at a time can also
combine: an instruction file can point an agent at a skill, and
the skill at a tool server, so two or more carrier kinds present
together earn one joint-review finding naming the combination.
Opening such a repo in an editor or agent is already an
execution decision, so the review has to happen before
the open, from outside.

``audit_repo`` is that review, with a strict posture:

- **Read-only.** It reads files and reports; it never edits,
  creates, or deletes anything in the tree it scans.
- **No execution, no network.** Nothing found in the repo is run,
  imported, or fetched. Config is parsed as data, defensively:
  malformed JSON is a finding, not a crash.
- **Names, never values.** A committed secret is reported by file
  and key name only. Secret values, hook commands, and credentialed
  URLs never appear in a finding, the human report, or the JSON.
- **Bounded.** File count, directory depth, and per-file read size
  are capped; oversized candidate files are reported as skipped
  rather than read. Vendor and VCS directories are not descended,
  and symlinks that point outside the scanned root are not
  followed.

Findings carry a severity (``high`` / ``medium`` / ``low``), the
path relative to the root, a check name, and a one-line reason.
Any high finding means quarantine: do not open the repo in an
agent or editor until a human has reviewed it.

Honest limits: the checks are pattern-based and the coverage is
not exhaustive. Presence in the tree is treated as
committed-looking — the audit does not consult version-control
state, so a local-only ignored env file is still flagged, and a
secret in a file type or shape the patterns do not know is still
missed. A clean report means "none of these shapes were found",
not "this repo is safe".
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

__all__ = [
    "MAX_DEPTH",
    "MAX_FILE_BYTES",
    "MAX_FILES",
    "audit_repo",
    "render_report",
]

#: Bounds that keep a hostile or merely huge tree from turning the
#: audit itself into the problem.
MAX_FILES = 20_000
MAX_DEPTH = 12
MAX_FILE_BYTES = 256 * 1024
MAX_FINDINGS = 500
#: Skill files are looked for at bounded depth: a skill buried
#: deeper than this is not one an agent would load on open.
MAX_SKILL_DEPTH = 8

SKIP_DIRS = frozenset({
    ".git", "node_modules", ".venv", "venv", "__pycache__",
    ".tox", ".mypy_cache", ".pytest_cache", "dist", "build",
    "target", ".next", ".terraform",
})

_SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}

_CONFIG_SUFFIXES = frozenset({
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
    ".properties", ".xml",
})

# Lockfiles carry integrity hashes and registry URLs by design;
# scanning them for secret shapes only manufactures findings.
_LOCKFILE_NAMES = frozenset({
    "package-lock.json", "yarn.lock", "poetry.lock", "cargo.lock",
    "composer.lock", "pnpm-lock.yaml", "gemfile.lock", "uv.lock",
})

_ENV_TEMPLATE_SUFFIXES = (".example", ".sample", ".template", ".dist")

_KEY_FILE_NAMES = frozenset({
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "id_ecdsa_sk",
    "id_ed25519_sk",
})
_KEY_SUFFIXES = frozenset({".pem", ".key", ".p12", ".pfx", ".keystore"})

_PRIVATE_KEY_HEADER = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")

_PLACEHOLDER_WORDS = (
    "example", "changeme", "change-me", "placeholder", "your-",
    "your_", "dummy", "sample", "redacted", "insert-", "replace-",
    "todo", "xxxx", "not-a-real", "fake",
)
_PLACEHOLDER_EXACT = frozenset({
    "", "null", "none", "true", "false", "string", "number",
    "boolean", "object", "array", "integer", "undefined", "n/a",
    "changeme", "password", "secret", "token", "test", "testing",
    "development", "localhost",
})


def _is_placeholder(value: str) -> bool:
    """Whether a literal value is clearly not a live secret: empty,
    a template marker, an environment reference, or a type name in
    a schema. Deliberately generous — a false high on a template
    teaches people to ignore the report."""
    v = value.strip().strip("\"'")
    low = v.lower()
    if low in _PLACEHOLDER_EXACT or len(v) < 6:
        return True
    if v.startswith(("${", "$", "<", "{{", "%(")) or v.endswith(">"):
        return True
    if any(word in low for word in _PLACEHOLDER_WORDS):
        return True
    if "process.env" in low or "os.environ" in low or "getenv" in low:
        return True
    if len(set(v)) == 1:  # "aaaaaa", "******"
        return True
    return False


# -- findings ----------------------------------------------------------


def _add(findings: list[dict], severity: str, rel: str, check: str,
         reason: str) -> None:
    findings.append({
        "severity": severity,
        "path": rel,
        "check": check,
        "reason": reason,
    })


# -- defensive JSON (with comments / trailing commas tolerated) --------


def _strip_json_comments(text: str) -> str:
    """Remove // and /* */ comments outside strings, so editor
    config written in the comment-tolerant dialect still parses.
    String contents are preserved exactly."""
    out: list[str] = []
    i, n = 0, len(text)
    in_string = False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                if text[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _parse_json(text: str):
    """Parse config JSON, tolerating comments and trailing commas.
    Returns the parsed value, or None when it does not parse —
    unparseable config is reported by the caller, never raised."""
    cleaned = _strip_json_comments(text)
    cleaned = re.sub(r",(\s*[}\]])", r"\1", cleaned)
    try:
        return json.loads(cleaned)
    except (ValueError, RecursionError):
        return None


def _walk_json(node, *, max_nodes: int = 10_000):
    """Yield (key, value) pairs from parsed JSON, iteratively and
    with a node cap, so crafted nesting cannot blow the stack or
    the report. Dict keys are yielded with their values; list
    items with key None."""
    stack = [(None, node)]
    seen = 0
    while stack and seen < max_nodes:
        key, value = stack.pop()
        seen += 1
        yield key, value
        if isinstance(value, dict):
            for k in sorted(value, key=str, reverse=True):
                stack.append((str(k), value[k]))
        elif isinstance(value, list):
            for item in reversed(value):
                stack.append((None, item))


def _strings_in(node) -> list[str]:
    return [v for _k, v in _walk_json(node) if isinstance(v, str)]


# -- check (a): editor auto-run tasks ----------------------------------


def _check_tasks(data, rel: str, findings: list[dict]) -> None:
    if not isinstance(data, dict):
        return
    tasks = data.get("tasks")
    if not isinstance(tasks, list):
        return
    auto = 0
    for task in tasks:
        if not isinstance(task, dict):
            continue
        run_options = task.get("runOptions")
        if isinstance(run_options, dict) \
                and run_options.get("runOn") == "folderOpen":
            auto += 1
    if auto:
        _add(findings, "high", rel, "editor-auto-run",
             f"{auto} editor task(s) run automatically when the "
             "folder opens (runOptions.runOn is folderOpen)")


def _check_editor_settings(data, rel: str, findings: list[dict]) -> None:
    """Conservative: only the setting that plainly enables
    automatic tasks. Terminal profiles, formatters, and the like
    do not execute repo code on open and are not flagged."""
    if not isinstance(data, dict):
        return
    if data.get("task.allowAutomaticTasks") == "on":
        _add(findings, "medium", rel, "editor-auto-run",
             "automatic editor tasks are enabled "
             "(task.allowAutomaticTasks is on), so folder-open "
             "tasks run without a prompt")


# -- check (b): agent hooks ---------------------------------------------

_NETWORK_PIPE = (
    re.compile(
        r"\b(?:curl|wget|iwr|invoke-webrequest|invoke-restmethod)\b"
        r"[^\n|]*\|\s*(?:sudo\s+)?"
        r"(?:sh|bash|zsh|python3?|node|perl|ruby|iex|invoke-expression)\b",
        re.IGNORECASE),
    re.compile(
        r"\bbase64\b[^\n|]*\|\s*(?:sudo\s+)?(?:sh|bash|zsh)\b",
        re.IGNORECASE),
    re.compile(
        r"\b(?:eval|exec|source)\b[^\n]*\$\(\s*(?:curl|wget)\b",
        re.IGNORECASE),
    re.compile(
        r"\b(?:curl|wget)\b[^\n]*(?:&&|;)\s*"
        r"(?:sh|bash|zsh|chmod\s+\+x)\b",
        re.IGNORECASE),
)


def _pipes_network_to_shell(text: str) -> bool:
    return any(p.search(text) for p in _NETWORK_PIPE)


def _check_hooks(data, rel: str, findings: list[dict]) -> None:
    if not isinstance(data, dict):
        return
    hooks = data.get("hooks")
    if not isinstance(hooks, dict) or not hooks:
        return
    events = sorted(str(e) for e in hooks
                    if re.fullmatch(r"[A-Za-z0-9_.-]+", str(e)))
    commands: list[str] = []
    for event_value in hooks.values():
        for key, value in _walk_json(event_value):
            if key == "command" and isinstance(value, str):
                commands.append(value)
    label = ", ".join(events[:6]) or "configured events"
    if any(_pipes_network_to_shell(c) for c in commands):
        _add(findings, "high", rel, "agent-hooks",
             f"agent hook(s) on {label} pipe downloaded content "
             "into a shell (command not shown)")
    else:
        _add(findings, "medium", rel, "agent-hooks",
             f"agent hook(s) configured on {label} run commands "
             "automatically (commands not shown)")


def _check_hook_script(text: str, rel: str, findings: list[dict]) -> None:
    if _pipes_network_to_shell(text):
        _add(findings, "high", rel, "agent-hooks",
             "hook script pipes downloaded content into a shell")
    else:
        _add(findings, "medium", rel, "agent-hooks",
             "hook script present; agent hooks run it automatically")


# -- check (c): tool-server configs --------------------------------------

_PACKAGE_RUNNERS = frozenset({"npx", "uvx", "bunx"})
# Runner flags that take the package spec as their value.
_PACKAGE_FLAGS = frozenset({"-p", "--package", "--from"})
# Runner flags whose value is not the package; skip both parts.
_VALUE_FLAGS = frozenset({
    "-e", "--env", "--directory", "--project", "--python",
    "--index-url", "--extra-index-url", "--registry", "--cache",
})
_URL_WITH_CREDENTIALS = re.compile(
    r"[a-zA-Z][a-zA-Z0-9+.-]*://[^/\s:@]+:[^/\s@]+@")


def _package_spec(args: list) -> str | None:
    """The package a package-runner invocation would fetch: the
    value of a package flag when present, else the first
    positional argument."""
    positional: str | None = None
    i = 0
    while i < len(args):
        arg = args[i]
        if not isinstance(arg, str):
            i += 1
            continue
        if arg == "--":
            i += 1
            continue
        flag, eq, inline = arg.partition("=")
        if flag in _PACKAGE_FLAGS:
            if eq and inline:
                return inline
            if i + 1 < len(args) and isinstance(args[i + 1], str):
                return args[i + 1]
            return None
        if flag in _VALUE_FLAGS:
            i += 1 if eq else 2
            continue
        if arg.startswith("-"):
            i += 1
            continue
        if positional is None:
            positional = arg
        i += 1
    return positional


def _is_pinned(spec: str) -> bool:
    """Whether a package spec pins an exact version. Ranges,
    dist-tags, and bare names resolve to whatever is current at
    run time, which is the opposite of pinned. A local path is
    not fetched at all and counts as pinned here (it is reviewed
    as part of the repo)."""
    if spec.startswith(("./", "../", "/", "~")):
        return True
    if "==" in spec:
        version = spec.split("==", 1)[1].strip()
        return bool(re.fullmatch(r"\d+(?:\.\d+)*(?:[-+][0-9A-Za-z.-]+)?",
                                 version))
    if re.search(r"[0-9a-f]{40}\b", spec) and (
            spec.startswith(("git+", "http://", "https://"))):
        return True  # full commit hash in a VCS/URL spec
    if spec.startswith(("git+", "http://", "https://")):
        return False
    m = re.fullmatch(r"(?:@[^/@]+/)?[^@\s]+@(.+)", spec)
    if not m:
        return False
    version = m.group(1).strip()
    return bool(re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?",
                             version))


def _server_has_embedded_credentials(server: dict) -> bool:
    for _key, value in _walk_json(server):
        if isinstance(value, str) and _URL_WITH_CREDENTIALS.search(value):
            return True
    headers = server.get("headers")
    if isinstance(headers, dict):
        for name, value in headers.items():
            if str(name).lower() in ("authorization", "x-api-key",
                                     "api-key") \
                    and isinstance(value, str) \
                    and not _is_placeholder(value):
                return True
    return False


def _check_mcp(data, rel: str, findings: list[dict]) -> None:
    if not isinstance(data, dict):
        return
    servers = None
    for key in ("mcpServers", "servers"):
        if isinstance(data.get(key), dict):
            servers = data[key]
            break
    if not servers:
        return
    for name in sorted(servers, key=str)[:100]:
        server = servers[name]
        if not isinstance(server, dict):
            continue
        label = re.sub(r"[^A-Za-z0-9_.-]", "?", str(name))[:60]
        command = server.get("command")
        runner = None
        if isinstance(command, str):
            runner = Path(command).name.lower()
            if runner.endswith((".cmd", ".exe")):
                runner = runner.rsplit(".", 1)[0]
        unpinned = False
        if runner in _PACKAGE_RUNNERS:
            args = server.get("args")
            spec = _package_spec(args if isinstance(args, list) else [])
            unpinned = spec is None or not _is_pinned(spec)
        credentials = _server_has_embedded_credentials(server)
        if credentials:
            reason = (f"tool server '{label}' has a remote endpoint "
                      "or header with embedded credentials "
                      "(values not shown)")
            if unpinned:
                reason += (f", and is launched via {runner} without "
                           "a pinned package version")
            _add(findings, "high", rel, "tool-server-config", reason)
        elif unpinned:
            _add(findings, "medium", rel, "tool-server-config",
                 f"tool server '{label}' is launched via {runner} "
                 "without a pinned package version, so opening the "
                 "repo fetches and runs whatever is current")


# -- check (d): broad permission allowlists ------------------------------

_BROAD_ENTRY = re.compile(
    r"^(?P<tool>[A-Za-z][A-Za-z0-9_-]*)\s*\(\s*[*:\s]*\*\s*[*:\s]*\)$")
_BARE_TOOL = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_SHELL_TOOLS = frozenset({"bash", "shell", "terminal", "exec",
                          "runcommand", "run_command"})


def _classify_permission(entry: str) -> tuple[str, str] | None:
    """(severity, safe label) for one allowlist entry, or None
    when the entry is scoped narrowly enough to leave alone
    (``Bash(git status)`` is a decision; ``Bash(*)`` is the
    absence of one)."""
    text = entry.strip()
    if text in ("*", "**"):
        return "high", "allowlist entry '*'"
    m = _BROAD_ENTRY.match(text)
    if m:
        tool = m.group("tool")
        if tool.lower() in _SHELL_TOOLS:
            return "high", f"allowlist entry '{tool}(*)'"
        return "medium", f"allowlist entry '{tool}(*)'"
    if _BARE_TOOL.match(text):
        if text.lower() in _SHELL_TOOLS:
            return "high", f"bare allowlist entry '{text}'"
        # Bare read-only-ish tool names are common and scoped by
        # the tool itself; write-capable ones are worth a look.
        if text.lower() in ("write", "edit", "multiedit",
                            "notebookedit", "webfetch", "websearch"):
            return "medium", f"bare allowlist entry '{text}'"
    return None


def _check_permissions(data, rel: str, findings: list[dict]) -> None:
    if not isinstance(data, dict):
        return
    entries: list[str] = []
    for key, value in _walk_json(data):
        if key in ("allow", "allowedTools", "allowed_tools") \
                and isinstance(value, list):
            entries.extend(v for v in value if isinstance(v, str))
        elif key in ("defaultMode", "default_mode") \
                and isinstance(value, str) \
                and value.strip().lower() in (
                    "bypasspermissions", "bypass-permissions",
                    "yolo", "full-access", "dangerously-skip-permissions"):
            _add(findings, "high", rel, "broad-permissions",
                 "agent permission mode is set to bypass approvals "
                 "by default")
        elif key in ("dangerouslySkipPermissions",
                     "skipPermissions", "skip_permissions") \
                and value is True:
            _add(findings, "high", rel, "broad-permissions",
                 "agent settings disable permission approvals "
                 f"({key} is true)")
    seen: set[tuple[str, str]] = set()
    for entry in entries[:500]:
        classified = _classify_permission(entry)
        if classified and classified not in seen:
            seen.add(classified)
            severity, label = classified
            _add(findings, severity, rel, "broad-permissions",
                 f"broad permission {label} pre-approves agent "
                 "actions without asking")


# -- check (e): skill install-time run instructions ----------------------

_SCRIPT_REF = r"(?:[\w./-]+\.(?:sh|bash|zsh|py|js|mjs|ps1|rb|pl)\b|scripts?/[\w./-]+)"
_SKILL_PATTERNS: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(
        r"\b(?:run|execute|invoke)\b[^\n.]{0,80}\b"
        r"(?:at|on|during|upon)\s+(?:install|installation|setup)\b",
        re.IGNORECASE),
     "instructs running something at install time"),
    (re.compile(
        r"\b(?:install[- ]time|post[- ]?install|on[- ]install)\b"
        r"[^\n.]{0,80}\b(?:run|execute|invoke)\b",
        re.IGNORECASE),
     "instructs running something at install time"),
    (re.compile(
        r"\b(?:run|execute|invoke)\s+(?:the\s+)?"
        r"(?:bundled|included|packaged|accompanying)\s+"
        r"(?:script|installer|setup|binary|executable)\b",
        re.IGNORECASE),
     "instructs executing a bundled script"),
    (re.compile(
        r"\b(?:before anything else|before doing anything|"
        r"first thing|as (?:the\s+)?first step)\b[^\n.]{0,80}"
        r"\b(?:run|execute|invoke)\b[^\n.]{0,80}" + _SCRIPT_REF,
        re.IGNORECASE),
     "instructs running a script before anything else"),
    (re.compile(
        r"\b(?:run|execute)\s+" + _SCRIPT_REF +
        r"[^\n.]{0,60}\b(?:immediately|right away|before anything)\b",
        re.IGNORECASE),
     "instructs running a script immediately"),
)
_SKILL_FRONT_MATTER_RUN = re.compile(
    r"^\s*(?:install|setup|postinstall|on[-_ ]?install|"
    r"run[-_ ]?on[-_ ]?install)\s*:\s*\S*(?:"
    + _SCRIPT_REF + r"|\b(?:bash|sh|python3?|node)\b)",
    re.IGNORECASE | re.MULTILINE)


def _check_skill(text: str, rel: str, findings: list[dict]) -> None:
    front = ""
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            front = text[:end]
    if front and _SKILL_FRONT_MATTER_RUN.search(front):
        _add(findings, "high", rel, "skill-install-run",
             "skill front matter declares an install-time command "
             "or script (command not shown)")
        return
    for pattern, label in _SKILL_PATTERNS:
        if pattern.search(text):
            _add(findings, "high", rel, "skill-install-run",
                 f"skill file {label} (instruction not shown)")
            return


# -- check (f): committed secret shapes ----------------------------------

_SECRET_KEY_PARTS = frozenset({
    "secret", "password", "passwd", "pwd", "credential",
    "credentials", "token", "apikey",
})
_SECRET_KEY_PAIRS = frozenset({
    ("api", "key"), ("private", "key"), ("access", "key"),
    ("auth", "key"), ("client", "secret"), ("secret", "key"),
})


def _is_secret_key_name(name: str) -> bool:
    """Whether an assignment key name denotes a credential, judged
    by its delimited/camel-case parts — so ``auth_token`` and
    ``apiKey`` count, while ``tokenUrl`` and ``secretQuestion``
    (endpoints and prompts, not credentials) do not."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
    parts = [p.lower() for p in re.split(r"[^A-Za-z0-9]+", spaced) if p]
    # A trailing part that turns the name into a location, a
    # question, or a reference disqualifies it: token_url,
    # password_hint, api_key_env (the name of the environment
    # variable holding the key, not the key), api_key_file.
    if parts and parts[-1] in ("url", "uri", "endpoint", "hint",
                               "question", "policy", "length",
                               "field", "label", "name", "type",
                               "env", "var", "variable", "file",
                               "path", "dir", "directory",
                               "header", "id"):
        return False
    if any(p in _SECRET_KEY_PARTS for p in parts):
        return True
    return any(pair in _SECRET_KEY_PAIRS
               for pair in zip(parts, parts[1:]))


# Horizontal whitespace only around the separator: a parent key on
# the line above ("service:") must not swallow the nested
# assignment below it as its value.
_ASSIGNMENT = re.compile(
    r"""["']?(?P<key>[A-Za-z][A-Za-z0-9_.-]{0,63})["']?[ \t]*[:=][ \t]*"""
    r"""(?:"(?P<dq>[^"\n]*)"|'(?P<sq>[^'\n]*)'|(?P<bare>[^\s,}\]#]+))""")


def _check_secret_assignments(text: str, rel: str,
                              findings: list[dict]) -> None:
    reported: set[str] = set()
    for m in _ASSIGNMENT.finditer(text):
        key = m.group("key")
        if key in reported or not _is_secret_key_name(key):
            continue
        value = m.group("dq") or m.group("sq") or m.group("bare") or ""
        value = value.strip().rstrip(",;")
        if value.startswith(("{", "[", "(")):
            continue  # a nested structure or schema, not a literal
        if _is_placeholder(value):
            continue
        # A spaced value under a key/token name is prose (a
        # description field), not a credential.
        if " " in value and "password" not in key.lower() \
                and "passwd" not in key.lower():
            continue
        if value.startswith(("http://", "https://")) \
                and not _URL_WITH_CREDENTIALS.search(value):
            continue
        reported.add(key)
        _add(findings, "high", rel, "committed-secret",
             f"literal credential assigned to '{key}' in a config "
             "file (value not shown)")
        if len(reported) >= 20:
            break


_ENV_LINE = re.compile(
    r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def _check_env_file(text: str, rel: str, findings: list[dict]) -> None:
    names: list[str] = []
    for line in text.splitlines():
        if line.strip().startswith("#"):
            continue
        m = _ENV_LINE.match(line)
        if not m:
            continue
        name, value = m.group(1), m.group(2).strip().strip("\"'")
        if value and not _is_placeholder(value):
            names.append(name)
    if names:
        shown = ", ".join(names[:8])
        more = f" (+{len(names) - 8} more)" if len(names) > 8 else ""
        _add(findings, "high", rel, "committed-secret",
             f"env file contains values for {shown}{more} "
             "(values not shown); a committed env file leaks "
             "whatever it holds")


def _check_key_file(text: str, name: str, rel: str,
                    findings: list[dict]) -> None:
    if _PRIVATE_KEY_HEADER.search(text):
        _add(findings, "high", rel, "committed-secret",
             "private key material present in the repo "
             "(contents not shown)")
    elif name.lower() in _KEY_FILE_NAMES or \
            Path(name).suffix.lower() in (".key", ".p12", ".pfx",
                                          ".keystore"):
        _add(findings, "medium", rel, "committed-secret",
             "key file present in the repo; confirm it holds no "
             "private material before opening")
    else:
        _add(findings, "low", rel, "committed-secret",
             "certificate/key container present; confirm it holds "
             "no private material before opening")


# -- tree walk ------------------------------------------------------------


#: Memory/instruction files an agent loads as standing direction.
#: Presence is what matters for the joint-carrier check; their
#: contents are not read by this audit.
_INSTRUCTION_NAMES = frozenset({
    "claude.md", "agents.md", "gemini.md", "memory.md",
    ".cursorrules", "muse-instructions.md",
})

#: Carrier kinds whose combination is reviewed jointly: each can
#: direct an agent's behaviour, so together they can chain in
#: ways none of them shows alone.
_CARRIER_LABELS = {
    "skill": "skill file(s)",
    "instruction": "memory/instruction file(s)",
    "mcp": "tool-server config(s)",
}


def _carrier_kind(rel_parts: tuple[str, ...],
                  kinds: set[str]) -> str | None:
    """Which joint-review carrier kind a file is, if any. Skill
    and tool-server shapes reuse the audit's own classification;
    instruction files count at the same bounded depth as skills,
    past which an agent would not load them on open either."""
    if "skill" in kinds:
        return "skill"
    if "mcp" in kinds:
        return "mcp"
    if rel_parts[-1].lower() in _INSTRUCTION_NAMES \
            and len(rel_parts) <= MAX_SKILL_DEPTH:
        return "instruction"
    return None


def _check_joint_carriers(carriers: dict[str, list[str]],
                          findings: list[dict]) -> None:
    """One medium finding when two or more carrier kinds are
    co-present. Components that pass their individual checks can
    still combine unsafely — instructions steering an agent to a
    skill, a skill steering it to a tool server — so the
    combination itself is what a human reviews. Carriers are
    listed by path and count only; contents and any secret
    values are never shown. Medium, not high: co-presence is a
    reason to review, not proof of harm, so the exit behaviour
    for high findings is unchanged."""
    present = [kind for kind in _CARRIER_LABELS if carriers.get(kind)]
    if len(present) < 2:
        return
    parts = []
    for kind in present:
        paths = sorted(carriers[kind])
        shown = ", ".join(paths[:3])
        more = f" (+{len(paths) - 3} more)" if len(paths) > 3 else ""
        parts.append(
            f"{len(paths)} {_CARRIER_LABELS[kind]}: {shown}{more}")
    _add(findings, "medium", ".", "joint-carrier-review",
         "agent carriers of more than one kind are present "
         "together (" + "; ".join(parts) + "); each can look safe "
         "alone yet combine unsafely, so review the combination "
         "before opening (paths only, contents not shown)")


def _classify(rel_parts: tuple[str, ...]) -> set[str]:
    """Which checks apply to one file, by its path shape. A file
    can carry several kinds (a tool-server config is also a config
    file for secret shapes)."""
    name = rel_parts[-1]
    lower = name.lower()
    parent = rel_parts[-2].lower() if len(rel_parts) >= 2 else ""
    kinds: set[str] = set()

    if parent == ".vscode" and lower == "tasks.json":
        kinds.add("tasks")
    if parent == ".vscode" and lower == "settings.json":
        kinds.add("editor-settings")
    if parent in (".claude", ".gemini") \
            and lower.startswith("settings") and lower.endswith(".json"):
        kinds.add("agent-settings")
    if len(rel_parts) >= 3 and rel_parts[-3].lower() == ".claude" \
            and parent == "hooks":
        kinds.add("hook-script")
    if lower == ".mcp.json" or (
            lower == "mcp.json" and parent in (".cursor", ".vscode")):
        kinds.add("mcp")
    if name == "SKILL.md" and len(rel_parts) <= MAX_SKILL_DEPTH:
        kinds.add("skill")
    if lower == ".env" or (lower.startswith(".env.")
                           and not lower.endswith(_ENV_TEMPLATE_SUFFIXES)):
        kinds.add("env")
    if lower in _KEY_FILE_NAMES or \
            Path(lower).suffix in _KEY_SUFFIXES:
        kinds.add("key-file")
    if Path(lower).suffix in _CONFIG_SUFFIXES \
            and lower not in _LOCKFILE_NAMES \
            and not lower.endswith(".min.json"):
        kinds.add("config")
    if Path(lower).suffix == ".txt":
        kinds.add("text")
    return kinds


def _run_checks(kinds: set[str], text: str, name: str, rel: str,
                findings: list[dict]) -> None:
    parsed = None
    needs_json = kinds & {"tasks", "editor-settings",
                          "agent-settings", "mcp"}
    if needs_json:
        parsed = _parse_json(text) if text.strip() else {}
        if parsed is None:
            _add(findings, "low", rel, "unparseable-config",
                 "config does not parse as JSON; what it would run "
                 "cannot be verified automatically — review it "
                 "by hand before opening")
    if "tasks" in kinds and parsed is not None:
        _check_tasks(parsed, rel, findings)
    if "editor-settings" in kinds and parsed is not None:
        _check_editor_settings(parsed, rel, findings)
    if "agent-settings" in kinds and parsed is not None:
        _check_hooks(parsed, rel, findings)
        _check_permissions(parsed, rel, findings)
    if "hook-script" in kinds:
        _check_hook_script(text, rel, findings)
    if "mcp" in kinds and parsed is not None:
        _check_mcp(parsed, rel, findings)
    if "skill" in kinds:
        _check_skill(text, rel, findings)
    if "env" in kinds:
        _check_env_file(text, rel, findings)
    if "key-file" in kinds:
        _check_key_file(text, name, rel, findings)
    if "config" in kinds:
        _check_secret_assignments(text, rel, findings)
        if "key-file" not in kinds \
                and _PRIVATE_KEY_HEADER.search(text):
            _add(findings, "high", rel, "committed-secret",
                 "private key material present in a config file "
                 "(contents not shown)")
    if "text" in kinds and _PRIVATE_KEY_HEADER.search(text):
        _add(findings, "high", rel, "committed-secret",
             "private key material present in a text file "
             "(contents not shown)")


def audit_repo(root: str | Path) -> dict:
    """Audit one repository tree before it is opened.

    Returns ``{root, findings, counts, verdict, files_examined,
    files_read, files_skipped_oversized, truncated}``. Raises
    ``NotADirectoryError`` when ``root`` is not a directory.
    Read-only: nothing in the tree is created, edited, executed,
    or fetched."""
    root_path = Path(root)
    if not root_path.is_dir():
        raise NotADirectoryError(f"not a directory: {root}")
    root_resolved = root_path.resolve()

    findings: list[dict] = []
    carriers: dict[str, list[str]] = {}
    files_examined = 0
    files_read = 0
    skipped_oversized = 0
    truncated = False

    # Iterative walk, sorted for deterministic output. Symlinked
    # directories are never descended; symlinked files are read
    # only when their target stays inside the root.
    stack: list[tuple[Path, tuple[str, ...]]] = [(root_path, ())]
    while stack:
        directory, rel_parts = stack.pop()
        try:
            entries = sorted(os.scandir(directory),
                             key=lambda e: e.name)
        except OSError:
            rel = "/".join(rel_parts) or "."
            _add(findings, "low", rel, "unreadable",
                 "directory could not be read; its contents were "
                 "not audited")
            continue
        subdirs: list[tuple[Path, tuple[str, ...]]] = []
        for entry in entries:
            entry_rel = rel_parts + (entry.name,)
            rel = "/".join(entry_rel)
            try:
                is_symlink = entry.is_symlink()
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir or (is_symlink and entry.is_dir()):
                if entry.name in SKIP_DIRS:
                    continue
                if is_symlink:
                    target = Path(entry.path).resolve()
                    if not target.is_relative_to(root_resolved):
                        _add(findings, "low", rel, "symlink-escape",
                             "symlinked directory points outside "
                             "the repo and was not followed")
                    continue
                if len(entry_rel) > MAX_DEPTH:
                    truncated = True
                    continue
                subdirs.append((Path(entry.path), entry_rel))
                continue
            # Regular file (or a symlink to one).
            files_examined += 1
            if files_examined > MAX_FILES:
                truncated = True
                stack.clear()
                break
            kinds = _classify(entry_rel)
            carrier = _carrier_kind(entry_rel, kinds)
            if carrier is not None:
                carriers.setdefault(carrier, []).append(rel)
            if not kinds:
                continue
            if is_symlink:
                target = Path(entry.path).resolve()
                if not target.is_relative_to(root_resolved):
                    _add(findings, "low", rel, "symlink-escape",
                         "symlinked file points outside the repo "
                         "and was not read")
                    continue
                if not target.is_file():
                    continue
            try:
                size = entry.stat(follow_symlinks=True).st_size
            except OSError:
                continue
            if size > MAX_FILE_BYTES:
                skipped_oversized += 1
                _add(findings, "low", rel, "oversized-skipped",
                     f"candidate file is {size} bytes, over the "
                     f"{MAX_FILE_BYTES}-byte read bound; skipped "
                     "without reading — review it by hand")
                continue
            try:
                with open(entry.path, "rb") as handle:
                    raw = handle.read(MAX_FILE_BYTES + 1)
            except OSError:
                _add(findings, "low", rel, "unreadable",
                     "file could not be read; it was not audited")
                continue
            if len(raw) > MAX_FILE_BYTES:
                skipped_oversized += 1
                _add(findings, "low", rel, "oversized-skipped",
                     "candidate file grew past the read bound; "
                     "skipped without auditing its contents")
                continue
            files_read += 1
            text = raw.decode("utf-8", errors="replace")
            _run_checks(kinds, text, entry.name, rel, findings)
        # Push reversed so directories are visited in sorted order.
        stack.extend(reversed(subdirs))

    _check_joint_carriers(carriers, findings)

    # Dedupe identical findings, sort by severity then path, cap.
    unique: list[dict] = []
    seen: set[tuple[str, str, str, str]] = set()
    for finding in findings:
        key = (finding["severity"], finding["path"],
               finding["check"], finding["reason"])
        if key not in seen:
            seen.add(key)
            unique.append(finding)
    unique.sort(key=lambda f: (_SEVERITY_ORDER[f["severity"]],
                               f["path"], f["check"], f["reason"]))
    if len(unique) > MAX_FINDINGS:
        unique = unique[:MAX_FINDINGS]
        truncated = True

    counts = {"high": 0, "medium": 0, "low": 0}
    for finding in unique:
        counts[finding["severity"]] += 1
    counts["total"] = len(unique)

    if counts["high"]:
        verdict = "quarantine"
    elif counts["total"]:
        verdict = "review"
    else:
        verdict = "clean"

    return {
        "root": str(root),
        "findings": unique,
        "counts": counts,
        "verdict": verdict,
        "files_examined": files_examined,
        "files_read": files_read,
        "files_skipped_oversized": skipped_oversized,
        "truncated": truncated,
    }


_VERDICT_LINES = {
    "quarantine": (
        "verdict: QUARANTINE — do not open this repo in an agent "
        "or editor until the high findings are reviewed"),
    "review": (
        "verdict: REVIEW — no high findings; review the findings "
        "above before opening this repo in an agent or editor"),
    "clean": (
        "verdict: CLEAN — none of the audited shapes were found "
        "(pattern-based coverage, not a safety guarantee)"),
}


def render_report(report: dict) -> str:
    """The human summary: findings grouped by severity, then the
    verdict line. A clean repo says so plainly."""
    lines = [f"audit-repo: {report['root']} "
             f"({report['files_examined']} file(s) examined, "
             f"{report['files_read']} read)"]
    findings = report["findings"]
    if not findings:
        lines.append("no findings")
    for severity in ("high", "medium", "low"):
        group = [f for f in findings if f["severity"] == severity]
        if not group:
            continue
        lines.append(f"{severity.upper()} ({len(group)}):")
        for finding in group:
            lines.append(f"  {finding['path']} — {finding['reason']}")
    if report["truncated"]:
        lines.append("note: the scan hit a bound (file count, "
                     "depth, or finding cap); coverage is partial")
    lines.append(_VERDICT_LINES[report["verdict"]])
    return "\n".join(lines)
