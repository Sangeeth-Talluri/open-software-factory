"""Error taxonomy: one hierarchy, consistent CLI rendering, stable
exit codes.

Every error the factory raises on purpose is an :class:`OSFError`.
The CLI catches them, prints ``error (<Kind>): message`` to stderr,
and exits with the class's ``exit_code``:

====  ====================  ==========================================
code  kinds                   meaning
====  ====================  ==========================================
1     CheckError,           a check, the store, or a run failed
      StoreError,
      IntakeError,
      RatchetError
2     SpecError,            the user gave the factory something
      ConfigError,          invalid: no work was started
      EvalError
3     ProviderError,        a model provider or harness is missing,
      HarnessError          unconfigured, or unreachable
====  ====================  ==========================================

Older modules defined their own error classes (``models.ModelError``,
``config.ConfigError``, ``items.SpecError``, ``harnesses.HarnessError``).
Those names now alias the classes here, so existing imports — and the
exception behaviour of existing code — are unchanged.
"""

from __future__ import annotations


class OSFError(Exception):
    """Base class for every deliberate factory error."""

    exit_code = 1
    kind = "error"


class SpecError(OSFError, ValueError):
    """A work-item spec is missing required content or fields."""

    exit_code = 2
    kind = "spec"


class ConfigError(OSFError, ValueError):
    """factory.yaml is missing, malformed, or inconsistent."""

    exit_code = 2
    kind = "config"


class EvalError(OSFError, ValueError):
    """An eval suite, case, or eval-run reference is invalid."""

    exit_code = 2
    kind = "eval"


class ProviderError(OSFError, RuntimeError):
    """A model provider could not produce an answer."""

    exit_code = 3
    kind = "provider"


class ModelNotConfigured(ProviderError):
    """The provider is missing required configuration (e.g. API key)."""

    kind = "provider-config"


class HarnessError(OSFError, RuntimeError):
    """A harness failed or was misconfigured."""

    exit_code = 3
    kind = "harness"


class HarnessUnavailable(HarnessError):
    """The harness cannot run in this environment (e.g. CLI missing)."""

    kind = "harness-unavailable"


class CheckError(OSFError, RuntimeError):
    """A check could not run or timed out."""

    exit_code = 1
    kind = "check"


class StoreError(OSFError, RuntimeError):
    """The state store could not read or write."""

    exit_code = 1
    kind = "store"


class IntakeError(OSFError, RuntimeError):
    """An intake source could not produce draft work items."""

    exit_code = 1
    kind = "intake"


class IntakeUnavailable(IntakeError):
    """The intake source itself is missing (e.g. no `gh` CLI)."""

    exit_code = 3
    kind = "intake-unavailable"


class RatchetError(OSFError, ValueError):
    """A ratchet-gate rule was violated (e.g. raising the baseline)."""

    exit_code = 1
    kind = "ratchet"


class FixtureError(OSFError, ValueError):
    """A behavior-fixture file is invalid, tampered with, or diverged."""

    exit_code = 1
    kind = "fixture"


class PRError(OSFError, RuntimeError):
    """Opening a pull request failed."""

    exit_code = 3
    kind = "pr"


class PRUnavailable(PRError):
    """`gh` is missing, so no PR can be opened."""

    kind = "pr-unavailable"
