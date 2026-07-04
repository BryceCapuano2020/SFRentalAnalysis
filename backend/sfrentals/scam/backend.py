"""Pluggable stage-2 LLM backends (DESIGN §5).

Two impls behind one `classify(reqs) -> [LLMVerdict]` interface:

* ``api``        — Anthropic SDK, one structured call per listing (unchanged
                   behavior; needs a real ANTHROPIC_API_KEY).
* ``claude-cli`` — headless Claude Code CLI via subscription auth (no API key).
                   All ambiguous listings in a cycle batch into ONE ``claude -p``
                   invocation (array in, array of verdicts out) to amortize the
                   ~2s + fixed system-prompt overhead per call.

Selection (env ``SCAM_LLM_BACKEND``): explicit ``api``/``claude-cli`` wins;
otherwise auto → ``api`` when a real API key is set, else ``claude-cli`` when the
CLI is on PATH, else ``api`` (which fail-opens with ``no_api_key``). A
``claude-cli`` selection with no ``claude`` on PATH is a startup config error —
never a per-listing fail-open (the CLI is absent inside the scraper container).

The CLI path fail-opens (→ ``needs_review``, i.e. PASS) on non-zero exit,
timeout, ``is_error: true``, or unparseable output, matching the SDK path (§6:
false rejects are unrecoverable, so infra failure must not mass-reject).
"""
from __future__ import annotations

import json
import shutil
import subprocess
from typing import Protocol

import structlog

from ..config import settings
from . import llm
from .context import ScamContext

log = structlog.get_logger(__name__)

_PLACEHOLDER_KEY = "sk-ant-..."  # the .env.example stand-in

# Vision is API-backend-only (settings.max_image_listings_per_batch): at most
# this many image-bearing listings attach photos per batch (each capped at
# settings.max_images_per_listing) so a busy cycle can't balloon token cost.
# The remainder go text-only.


class BackendError(RuntimeError):
    """Misconfiguration surfaced loudly at startup (not a per-listing failure)."""


class Backend(Protocol):
    def classify(self, ctxs: list[ScamContext]) -> list[llm.LLMVerdict]:
        ...


class ApiBackend:
    """Anthropic SDK path — one structured call per listing. Attaches listing
    photos for price-driven ambiguity only, under both vision caps."""

    def __init__(self, client=None):
        self._client = client

    def classify(self, ctxs: list[ScamContext]) -> list[llm.LLMVerdict]:
        out, image_budget = [], settings.max_image_listings_per_batch
        for ctx in ctxs:
            attach = ctx.vision_eligible and bool(ctx.image_urls) and image_budget > 0
            if attach:
                image_budget -= 1
            out.append(llm.classify(ctx, client=self._client, attach_images=attach))
        return out


# --- claude-cli batch prompt (shares llm._SYSTEM + llm._prompt with the API path) ---
# The single batched `claude -p` call is TEXT-ONLY: tool-enabled -p (needed to
# attach images) is a reliability risk in the unattended LaunchAgent, so vision
# stays on the API backend. The CLI still gets per-listing photo metadata (count
# + image-dup signal) — rendered inline by llm._prompt.
_CLI_INSTRUCTIONS = (
    "Classify EACH of the {n} listings below. Judge near-identical listings "
    "CONSISTENTLY: same broker, title format, or open-house series must not get "
    "contradictory verdicts within this batch. Reply with ONLY a JSON array of "
    "{n} objects in the same order — no prose, no markdown fences — each: "
    '{{"verdict": "clean"|"scam", "confidence": <0-1>, '
    '"reason_code": "<short_snake_case>", "signals": ["<corroborating_signal>", ...]}}.'
)


def _batch_prompt(ctxs: list[ScamContext]) -> str:
    blocks = [
        f"===== LISTING {i} =====\n{llm._prompt(ctx)}"
        for i, ctx in enumerate(ctxs)
    ]
    return "\n\n".join([
        llm._SYSTEM,
        _CLI_INSTRUCTIONS.format(n=len(ctxs)),
        *blocks,
    ])


def _strip_fences(text: str) -> str:
    """Drop a leading ```json / ``` fence and trailing ``` if present."""
    s = text.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else ""
        if s.rstrip().endswith("```"):
            s = s.rstrip()[:-3]
    return s.strip()


class ClaudeCliBackend:
    """Headless Claude Code CLI path — ctxs split into chunks of
    ``settings.claude_cli_chunk_size``, one `claude -p` invocation per chunk.
    A chunk-level failure (timeout, is_error, bad JSON, count mismatch)
    fail-opens only that chunk's slots — a bad call no longer blasts the
    whole cycle."""

    def __init__(self, binary: str | None = None, model: str | None = None,
                 timeout_s: float | None = None, chunk_size: int | None = None):
        self._bin = binary or settings.claude_cli_bin
        self._model = model or settings.llm_model
        self._timeout = timeout_s if timeout_s is not None else settings.claude_cli_timeout_s
        self._chunk_size = chunk_size if chunk_size is not None else settings.claude_cli_chunk_size

    def classify(self, ctxs: list[ScamContext]) -> list[llm.LLMVerdict]:
        out: list[llm.LLMVerdict] = []
        for start in range(0, len(ctxs), max(self._chunk_size, 1)):
            out.extend(self._classify_chunk(ctxs[start:start + self._chunk_size]))
        return out

    def _classify_chunk(self, chunk: list[ScamContext]) -> list[llm.LLMVerdict]:
        failopen = [llm.FAILOPEN] * len(chunk)
        try:
            proc = subprocess.run(
                [self._bin, "-p", _batch_prompt(chunk),
                 "--model", self._model, "--output-format", "json"],
                capture_output=True, text=True, timeout=self._timeout,
            )
        except subprocess.TimeoutExpired:
            log.warning("cli_timeout", n=len(chunk))
            return failopen
        except OSError as exc:  # binary vanished mid-run, etc.
            log.warning("cli_spawn_error", err=str(exc))
            return failopen

        if proc.returncode != 0:
            log.warning("cli_nonzero_exit", code=proc.returncode, err=proc.stderr[:500])
            return failopen
        return self._parse(proc.stdout, len(chunk))

    @staticmethod
    def _parse(stdout: str, n: int) -> list[llm.LLMVerdict]:
        failopen = [llm.FAILOPEN] * n
        try:
            outer = json.loads(stdout)
        except (json.JSONDecodeError, TypeError):
            log.warning("cli_bad_envelope")
            return failopen
        if not isinstance(outer, dict) or outer.get("is_error"):
            log.warning("cli_is_error", subtype=outer.get("subtype") if isinstance(outer, dict) else None)
            return failopen
        try:
            arr = json.loads(_strip_fences(str(outer.get("result", ""))))
        except json.JSONDecodeError:
            log.warning("cli_bad_result")
            return failopen
        if not isinstance(arr, list):
            log.warning("cli_result_not_array")
            return failopen
        # Per-listing map; fail-open any slot the model dropped or mangled.
        out: list[llm.LLMVerdict] = []
        for i in range(n):
            item = arr[i] if i < len(arr) else None
            out.append(llm.verdict_from(item) if isinstance(item, dict) else llm.FAILOPEN)
        if len(arr) != n:
            log.warning("cli_count_mismatch", want=n, got=len(arr))
        return out


def _has_real_key(key: str | None) -> bool:
    return bool(key) and key != _PLACEHOLDER_KEY


def _choose(name: str | None, has_real_key: bool, cli_available: bool) -> str:
    """Resolve to 'api' | 'claude-cli'; raise on an impossible selection."""
    if name in ("api", "claude-cli"):
        chosen = name
    elif name:
        raise BackendError(f"unknown SCAM_LLM_BACKEND: {name!r} (use 'api' or 'claude-cli')")
    else:  # auto
        chosen = "api" if has_real_key else ("claude-cli" if cli_available else "api")
    if chosen == "claude-cli" and not cli_available:
        raise BackendError(
            "SCAM_LLM_BACKEND=claude-cli but `claude` is not on PATH "
            "(the CLI is host-only; use SCAM_LLM_BACKEND=api in the container)"
        )
    return chosen


def resolve(client=None) -> Backend:
    """Build the configured backend. Raises BackendError on misconfiguration."""
    name = (settings.scam_llm_backend or "").strip().lower() or None
    cli_available = shutil.which(settings.claude_cli_bin) is not None
    chosen = _choose(name, _has_real_key(settings.anthropic_api_key), cli_available)
    log.info("scam_backend", backend=chosen)
    if chosen == "claude-cli":
        return ClaudeCliBackend()
    return ApiBackend(client=client)
