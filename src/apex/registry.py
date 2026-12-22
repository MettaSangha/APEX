"""Append-only experiment and run registry.

The registry is intentionally boring and local: SQLite plus canonical JSON. A
run record captures the exact configuration, dataset provenance, code version,
metrics, and attempt number. Records are never updated in place; a new attempt
gets a new run id. Promotion is a separate, explicit, approved action.

Promotion trust boundary: a promotion-eligible status (VALIDATED and peers)
can only be recorded with linked validation evidence — a passing validation
record naming a validator, a timestamp, and the run id of an existing
COMPLETED run in the same experiment — and promotion re-verifies that linkage
and requires an approver distinct from whoever recorded the run. Evidence
linkage and separation of duties are enforced by this code. Approver and
validator identities are attested strings, not authentication: a local
registry cannot authenticate a human, and this module does not claim to.
Likewise, code enforces that the evidence run exists, is COMPLETED, belongs
to the same experiment, and matches any recorded hash pin; whether that run
semantically validates this one remains a human attestation.
"""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


class RegistryError(RuntimeError):
    """Base class for registry failures."""


class ExperimentExists(RegistryError):
    """Raised when an experiment with that name already exists."""


class ExperimentNotFound(RegistryError):
    """Raised when an experiment does not exist."""


class RunNotFound(RegistryError):
    """Raised when a run does not exist."""


class RunAlreadyExists(RegistryError):
    """Raised when an explicit run id already exists."""


class InvalidPromotion(RegistryError):
    """Raised when a promotion violates the registry's explicit rules."""


#: Every run status the registry will record. Anything else is refused so a
#: typo or invented status cannot enter the lifecycle record.
RUN_STATUSES = frozenset(
    {"COMPLETED", "FAILED", "REJECTED", "VALIDATED", "PROMOTABLE", "READY_FOR_PROMOTION"}
)

#: Statuses that may be promoted. Recording one requires linked validation
#: evidence (see ExperimentRegistry._validate_validation_evidence).
PROMOTION_ELIGIBLE_STATUSES = frozenset({"VALIDATED", "PROMOTABLE", "READY_FOR_PROMOTION"})

_VALIDATION_PASS_STATUSES = frozenset({"PASS", "PASSED", "OK"})

# ---------------------------------------------------------------------------
# APEX-002 normalization contract (canonical; defined before implementation)
#
# Every provenance and lifecycle-claim decision in APEX — recording a
# promotion-eligible status, evidence qualification, promotion,
# best-run selection, tournament lifecycle capping, and resume-manifest
# claim refusal — is made by the canonical decision functions in this
# module (_provenance_decision, _manifest_claims_paper_trading) under
# this single contract. No downstream path re-normalizes, reinterprets,
# or bypasses them.
#
# 1. Unicode normalization: NFKC first (fullwidth/compatibility forms
#    fold to ASCII), then NFD with combining-mark (Mn) stripping
#    (accent folding: "synthétic" -> "synthetic"), then NFC. Zero-width
#    and soft-hyphen characters (U+200B-U+200D, U+2060, U+FEFF, U+00AD)
#    are removed wherever they appear, including inside a token.
#    Confusable folding: common Cyrillic/Greek/Latin lookalikes are
#    mapped to their Latin skeleton (UTS#39-style subset: Cyrillic
#    ѕ/е/с/р/а/о/у/х/і/ј/һ/т/н/к/м/в, Greek ο/ρ/τ/υ/χ/ι/κ/ν/ε/α/η/μ/ω,
#    and similar), so a visually identical homoglyph declaration
#    ("ѕynthetic", "pаper_trading") folds to the same token as the
#    ASCII spelling and fails closed identically. Encoded or split
#    markers (percent/base64 encoding, literal \uXXXX, HTML entities,
#    leet, ["syn", "thetic"]) are NOT decoded: no supported consumer
#    interprets them, so they are caller obfuscation equivalent to
#    omission — a documented caller-attestation residual
#    (APEX-010/011), not a form this contract claims to catch.
# 2. Case folding: Unicode casefold after normalization.
# 3. Key normalization: camelCase boundaries split (isSynthetic ->
#    is_synthetic; paperTradingEligible -> paper_trading_eligible;
#    acronym boundaries XMLData -> xml_data), then every run of
#    non-alphanumeric characters (underscore, hyphen, space, dot,
#    slash, colon...) is a separator. Canonical key form is folded
#    tokens joined by "_". The same tokenization applies to declared
#    string values (localFile / LOCAL-FILE / "local file" all declare
#    local_file; paper-trading / "paper trading" / paperTrading all
#    claim paper_trading).
# 4. Whitespace/separators: leading/trailing whitespace is ignored;
#    internal separator runs collapse. Concatenated forms with no
#    separator (syntheticdata, papertrading) match by substring /
#    concatenation, so removing a separator cannot hide a marker.
# 5. Synthetic indication: after folding, any occurrence of the
#    substring "synthetic" in the alphanumeric stream of a string
#    value counts, under any key, nested at any depth — except the
#    free-text allowlist below. Substring matching is deliberately
#    fail-closed: filenames/unrelated words containing it
#    (photosynthetic.csv, nonsynthetic) are treated as synthetic.
# 6. Synthetic-bearing keys: a key whose folded tokens contain
#    "synthetic" (synthetic, isSynthetic, syntheticFlag, synthétic)
#    with any value that is not an explicit false form counts.
#    Explicit false forms are exactly: False, None, numeric zero,
#    and the strings false/no/n/0/none/null/off (folded). Everything
#    else explicit — true/yes/1, empty containers, empty string,
#    bytes, objects, NaN — is ambiguous/malformed and fails closed.
# 7. Free-text allowlist (narrow): only the keys "notes" and
#    "description", and only when the value is a string or a list of
#    strings, may mention synthetic data without declaring it.
#    Structured values under those keys are scanned normally. No
#    other key is exempt.
# 8. Malformed/ambiguous treatment: conflicting declarations resolve
#    toward ineligible; unknown source types, missing/malformed
#    provenance, excessive nesting, and ambiguous sources
#    (mixed/unknown/empty) are ineligible. ALL source/source_type
#    declarations anywhere in the structure must agree and each be
#    eligible: a recognized source_type does not short-circuit an
#    ambiguous or conflicting source/origin/sources declaration, and
#    multiple distinct source values conflict. Duplicate keys that
#    normalize to the same provenance key (source/Source) with
#    differing values are a conflict, identically at every gate and
#    independent of insertion/serialization order; duplicates that
#    agree are not a conflict. Eligible provenance must be positively
#    declared real: a recognized source_type
#    (local_file/exchange/public_exchange/market_data/
#    real_market_data) or structured source+fingerprint. Ordinary
#    COMPLETED/REJECTED recording is unaffected; historical records
#    are preserved and fail closed at promotion gates.
# 9. Resume claims: a string value normalizing exactly to
#    paper_trading anywhere in the manifest (except free-text
#    reason/requirements/notes fields) is a claim, whatever key it
#    sits under (promotion_status, stage, promotion.next,
#    status.value...); lifecycle/status-claim fields must carry a
#    known schema value, anything else refuses resume; truthy keys
#    whose tokens contain paper + trading/trade in any spelling
#    (eligibleForPaperTrading, canPaperTrade) are claims. Free text
#    mentioning PAPER_TRADING (e.g. lifecycle_cap_reason,
#    promotion_requirements) is not a claim.
# 10. Whitelist eligibility (schema): promotion-eligible provenance
#    must match the recognized schema in _PROVENANCE_SCHEMA below —
#    the structured keys and value shapes inventoried from in-repo
#    producers (panel provenance, load_panel local_file/synthetic
#    merges, CLI dataset-from-report). Any structured key outside
#    the allowlist, at any depth (except symbol-keyed count maps
#    and free-text strings), any wrong value shape, any duplicate
#    normalized key with differing values, any non-ASCII key, and
#    any non-ASCII string value outside path-like fields
#    (path/store_path/source) and free text is ineligible. Any
#    string value outside free text containing a mixed/unknown
#    token (substring after folding, separators included) is
#    ambiguous and ineligible. Ordinary COMPLETED/REJECTED
#    recording is preserved regardless.
# 11. Container shapes, cross-level agreement, synonyms: a
#    provenance/dataset container must be a mapping or a list/tuple
#    of mappings, each fully schema-scanned; bare scalar items
#    (strings, numbers, None, booleans, bytes, sets) anywhere in a
#    container are malformed — every scalar outside free text is
#    either shape-validated and scanned or ineligible, never
#    silently skipped. Every allowlisted declaration key's values
#    must agree across all nesting levels (provider at top level
#    vs nested, fingerprint, timeframe, rows, ...); distinct
#    values conflict, order-independently. Declaration-field
#    string values are additionally substring-scanned for synthetic
#    synonyms (simulated/simulator/simulation, fake, artificial,
#    mock, fabricated, dummy, generated, test-data, testnet,
#    sandbox): a structured declaration of simulated origin is a
#    synthetic declaration whatever word it uses. Free text and
#    path-like locations (path/store_path) are not declaration
#    fields for the synonym scan; source/origin/sources are —
#    source is path-like for the non-ASCII rule (§10) but remains a
#    declaration field, so a synonym filename in source fails closed.
# 12. Exact identity agreement: identity-bearing fields (fingerprint,
#    source_sha256, path, store_path, timeframe, symbol) must agree
#    exactly across nesting levels; punctuation/case variants are
#    distinct identities and conflict. Declaration-name fields keep
#    normalized agreement (§11).
# 13. Structural bounds: cyclic structures are malformed/ineligible,
#    and every provenance/config/dataset/metrics/manifest walk is
#    iterative or depth-bounded with DAG memoization. Nesting beyond
#    _MAX_STRUCTURE_DEPTH (100), expansion beyond
#    _MAX_STRUCTURE_NODES (100_000) nodes, or expanded string bytes
#    beyond _MAX_STRUCTURE_BYTES (8,000,000 UTF-8 bytes, counted per
#    occurrence — aliased/shared strings expand, they do not hide)
#    fails closed — ineligible decision, RegistryError on record,
#    resume refusal — never RecursionError and never exponential or
#    aliasing-amplified time on aliased DAGs. Folding caches admit
#    only ASCII strings of at most 512 chars (ASCII folding cannot
#    expand; 128 entries per cache retain under ~2MB total worst
#    case) — non-ASCII strings are never cached, because NFKC/
#    casefold expansion (up to ~18x per char, e.g. U+FDFA) would
#    defeat an input-length cache bound. Declaration keys/values
#    longer than 4,096 chars, long non-ASCII structured manifest
#    strings, and aggregate structured non-ASCII beyond 32,768
#    chars across the whole structure (keys and values, charged per
#    expanded occurrence) fail closed (ineligible / resume refusal)
#    BEFORE any folding, free text exempt and uncounted (never
#    folded; long ASCII manifest values are legitimate and scanned
#    streaming), so folding-expansion transient cost is never
#    charged against an in-budget long value or an aggregate of
#    max-length expander strings; legitimate declarations (source
#    types, providers, fingerprints, symbols, unicode paths) are
#    far below both bounds. Remaining long-string folds (identity,
#    synthetic-flag, standalone marker scans) are chunked/streaming
#    with bounded memory and hash-sentinel results. Scan cost is
#    bounded by unique input plus the expanded byte budget.
#    Stored JSON read
#    back from the registry is size-bounded
#    (_MAX_STORED_JSON_BYTES, allowing canonical escaping overhead)
#    and deep/oversized legacy rows surface RegistryError, never
#    RecursionError. Legitimate provenance/config nesting is shallow
#    (single digits) and legitimate structures are far below the
#    byte bound; a 4MB expanded config still records.
# ---------------------------------------------------------------------------

_ZERO_WIDTH = dict.fromkeys(
    map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"), None
)

#: Confusable skeleton (UTS#39-style subset): Cyrillic/Greek/Latin
#: lookalikes mapped to the Latin letter they visually impersonate.
#: Applied after casefolding, so only lowercase forms are listed.
#: This makes a homoglyph declaration ("ѕynthetic" with Cyrillic
#: dze, "pаper_trading" with Cyrillic a) fold to the same token as
#: the ASCII spelling, instead of slipping past as an unknown key.
_CONFUSABLES = str.maketrans(
    {
        # Cyrillic lookalikes.
        "\u0430": "a",  # а
        "\u0435": "e",  # е
        "\u043e": "o",  # о
        "\u0440": "p",  # р
        "\u0441": "c",  # с
        "\u0443": "y",  # у
        "\u0445": "x",  # х
        "\u0455": "s",  # ѕ
        "\u0456": "i",  # і
        "\u0458": "j",  # ј
        "\u04bb": "h",  # һ
        "\u0442": "t",  # т
        "\u043d": "h",  # н (visual H)
        "\u043a": "k",  # к
        "\u043c": "m",  # м
        "\u0432": "b",  # в (visual B)
        "\u0433": "r",  # г
        "\u0501": "d",  # ԁ
        "\u051d": "w",  # ԝ
        # Greek lookalikes.
        "\u03b1": "a",  # α
        "\u03b5": "e",  # ε
        "\u03b9": "i",  # ι
        "\u03ba": "k",  # κ
        "\u03bd": "v",  # ν
        "\u03bf": "o",  # ο
        "\u03c1": "p",  # ρ
        "\u03c4": "t",  # τ
        "\u03c5": "u",  # υ
        "\u03c7": "x",  # χ
        "\u03b3": "y",  # γ
        "\u03b7": "n",  # η
        "\u03bc": "u",  # μ
        "\u03c9": "w",  # ω
        "\u03b2": "b",  # β
        # Latin/IPA lookalikes.
        "\u0251": "a",  # ɑ
        "\u0261": "g",  # ɡ
        "\u0269": "i",  # ɩ
        "\u2113": "l",  # ℓ
        "\u028f": "y",  # ʏ
        "\u0274": "n",  # ɴ
        "\u0131": "i",  # ı
        "\u03f2": "c",  # ϲ Greek lunate sigma
        "\u04ef": "y",  # ү Cyrillic u
        "\u014b": "n",  # ŋ
        "\u0167": "t",  # ŧ
        "\u0127": "h",  # ħ
        "\u057d": "s",  # ս Armenian seh
        "\u0254": "o",  # ɔ
        "\u025b": "e",  # ɛ
        "\u0263": "y",  # ɣ
        "\u028b": "v",  # ʋ
        "\u0282": "s",  # ʂ
        "\u0290": "z",  # ʐ
        "\u0256": "d",  # ɖ
        "\u0253": "b",  # ɓ
        "\u0257": "d",  # ɗ
        "\u0188": "c",  # ƈ
        "\u0192": "f",  # ƒ
        "\u0260": "g",  # ɠ
        "\u019a": "l",  # ƚ
        "\u0271": "m",  # ɱ
        "\u0272": "n",  # ɲ
        "\u0275": "o",  # ɵ
        "\u019f": "o",  # Ɵ
        "\u0288": "t",  # ʈ
        "\u0289": "u",  # ʉ
        "\u028c": "v",  # ʌ
        "\u01b4": "y",  # ƴ
        "\u0292": "z",  # ʒ
        "\u0561": "a",  # ա Armenian
        "\u0565": "e",  # ե
        "\u0578": "n",  # ո
        "\u0585": "o",  # օ
        "\u0581": "g",  # ց
        "\u0570": "h",  # հ
        "\u057a": "p",  # պ
        "\u057f": "t",  # տ
        "\u0571": "z",  # ձ
        "\u04bd": "h",  # ҽ Cyrillic
        "\u0454": "e",  # є
        "\u0457": "i",  # ї
        "\u0491": "g",  # ґ
        "\u0452": "h",  # ђ
        "\u0459": "h",  # љ
        "\u045a": "h",  # њ
        "\u045b": "h",  # ћ
        "\u045f": "x",  # џ
        "\u03f3": "j",  # ϳ
        "\u03f1": "p",  # ϱ
        "\u03f0": "k",  # ϰ
        "\u03f4": "o",  # ϴ
        "\u03f5": "e",  # ϵ
        "\u03f6": "e",  # ϶
    }
)


#: Folding caches retain at most 128 entries each and admit ONLY ASCII
#: strings of at most this many characters. ASCII folding cannot expand
#: (NFKC/casefold/confusables are length-preserving on ASCII), so a
#: cached entry holds the input, its folded form, and a token tuple
#: whose total token chars cannot exceed the input; the two caches
#: together retain under ~2MB worst case. Non-ASCII strings are never
#: cached: NFKC/casefold expansion reaches ~18x per char (U+FDFA folds
#: to 18 chars / 3 tokens), so an input-length threshold alone retained
#: ~127MB across 128 distinct 4,096-char expanders (APEX-002
#: re-review #10, finding 1Z). Larger strings are folded uncached, so
#: retention never accumulates across calls.
_FOLD_CACHE_MAX_CHARS = 512

#: Strings longer than this are folded chunked/streaming with bounded
#: memory and hash-sentinel results (see _fold_text/_text_tokens), and
#: declaration/manifest structured strings longer than this fail
#: closed before any folding (contract §13, finding 2Z). Legitimate
#: declarations are short ASCII (source types, providers, venues,
#: fingerprints, symbols, timeframes, paths); free text is exempt.
_MAX_DECLARATION_CHARS = 4096
_FOLD_STREAM_CHARS = 4096

#: Aggregate folding-expansion budget (contract §13, finding 3Z): the
#: per-string declaration bound alone is defeated by splitting an
#: expansion payload into many max-length strings (600 distinct
#: 4,096-char U+FDFA strings inside the 8MB byte budget cost ~97s of
#: repeated folding per decision). The pre-fold gate therefore also
#: caps TOTAL non-ASCII characters across all structured (non-free-
#: text) keys and string values in the whole structure, charged per
#: expanded occurrence — aliased strings/containers expand, they do
#: not hide. 32,768 non-ASCII chars fold to at most ~590k chars
#: (~18x worst case) per scan pass, a bounded transient; legitimate
#: non-ASCII provenance is path-like filenames, orders of magnitude
#: below the cap. Free-text strings are exempt and uncounted: they
#: are never folded. ASCII folding cannot expand and remains bounded
#: by the expanded byte budget.
_MAX_AGGREGATE_NON_ASCII_CHARS = 32768


def _fold_uncached(value: str) -> str:
    """Canonical form for provenance/claim matching (APEX-002).

    NFKC (fullwidth and compatibility forms fold to ASCII), zero-width
    removal, accent stripping (``synthétic`` -> ``synthetic``),
    casefolding, and confusable-skeleton folding (Cyrillic/Greek
    lookalikes map to the Latin letter they impersonate, so
    ``ѕynthetic`` -> ``synthetic``). Applied identically to keys and
    string values so a declaration cannot hide behind encoding,
    spelling, or homoglyph form.
    """
    folded = unicodedata.normalize("NFKC", value).translate(_ZERO_WIDTH)
    decomposed = unicodedata.normalize("NFD", folded)
    stripped = "".join(
        ch for ch in decomposed if unicodedata.category(ch) != "Mn"
    )
    return (
        unicodedata.normalize("NFC", stripped)
        .casefold()
        .translate(_CONFUSABLES)
    )


def _token_text_uncached(value: str) -> str:
    """Folded text with camelCase boundaries spaced, pre-tokenization."""
    folded = unicodedata.normalize("NFKC", value).translate(_ZERO_WIDTH)
    decomposed = unicodedata.normalize("NFD", folded)
    stripped = "".join(
        ch for ch in decomposed if unicodedata.category(ch) != "Mn"
    )
    # Split camelCase before casefolding destroys the boundary:
    # lower/digit -> Upper, and acronym -> Word (XMLData -> XML Data).
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", stripped)
    spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", spaced)
    return spaced.casefold().translate(_CONFUSABLES)


@functools.lru_cache(maxsize=128)
def _fold_text_cached(value: str) -> str:
    return _fold_uncached(value)


@functools.lru_cache(maxsize=128)
def _text_tokens_cached(value: str) -> tuple[str, ...]:
    """Folded alphanumeric tokens, with camelCase boundaries split.

    ``isSynthetic`` -> [is, synthetic]; ``paperTradingEligible`` ->
    [paper, trading, eligible]; ``data_origin``/``data-origin`` ->
    [data, origin]; ``synthétic`` -> [synthetic].
    """
    return tuple(
        re.findall(r"[^\W_]+", _token_text_uncached(value), flags=re.UNICODE)
    )


def _cacheable(value: str) -> bool:
    return len(value) <= _FOLD_CACHE_MAX_CHARS and value.isascii()


def _fold_chunks(value: str):
    """Yield folded chunks; transient memory is chunk-bounded.

    Chunkwise folding can differ from whole-string folding only at
    chunk boundaries (combining-sequence composition), which cannot
    create or hide a Latin marker and fails closed for equality:
    identical inputs still fold identically.
    """
    for start in range(0, len(value), _FOLD_STREAM_CHARS):
        yield _fold_uncached(value[start : start + _FOLD_STREAM_CHARS])


def _fold_text(value: str) -> str:
    if _cacheable(value):
        return _fold_text_cached(value)
    if len(value) <= _FOLD_STREAM_CHARS:
        return _fold_uncached(value)
    # Long value: never materialize the expanded fold (up to ~18x).
    # A hash sentinel preserves equality discrimination for identity
    # comparison while matching no known short value; a long
    # synthetic-flag string is therefore truthy (fail closed).
    digest = hashlib.sha256()
    for chunk in _fold_chunks(value):
        digest.update(chunk.encode("utf-8", "surrogatepass"))
    return f"\x00long-fold:{digest.hexdigest()}"


def _text_tokens(value: str) -> tuple[str, ...]:
    if _cacheable(value):
        return _text_tokens_cached(value)
    if len(value) <= _FOLD_STREAM_CHARS:
        return tuple(
            re.findall(
                r"[^\W_]+", _token_text_uncached(value), flags=re.UNICODE
            )
        )
    # Long value: hash the token stream chunkwise instead of
    # materializing a token tuple (finding 2Z). The sentinel token
    # preserves normalized-equality discrimination and contains no
    # marker token; substring marker scans use the streaming
    # _joined_stream_contains, not tokens.
    digest = hashlib.sha256()
    previous_in_token = False
    for start in range(0, len(value), _FOLD_STREAM_CHARS):
        text = _token_text_uncached(value[start : start + _FOLD_STREAM_CHARS])
        segments = list(re.finditer(r"[^\W_]+", text, flags=re.UNICODE))
        for index, segment in enumerate(segments):
            continues = (
                index == 0 and segment.start() == 0 and previous_in_token
            )
            if not continues:
                digest.update(b"\x00")
            digest.update(segment.group().encode("utf-8", "surrogatepass"))
        previous_in_token = bool(segments) and segments[-1].end() == len(text)
    return (f"longtokens{digest.hexdigest()}",)


_fold_text.cache_info = _fold_text_cached.cache_info  # type: ignore[attr-defined]
_fold_text.cache_clear = _fold_text_cached.cache_clear  # type: ignore[attr-defined]
_text_tokens.cache_info = _text_tokens_cached.cache_info  # type: ignore[attr-defined]
_text_tokens.cache_clear = _text_tokens_cached.cache_clear  # type: ignore[attr-defined]


def _normalized_key(key: Any) -> str:
    """Canonical ``snake_case`` form of a mapping key, or "" if not text."""
    if not isinstance(key, str):
        return ""
    return "_".join(_text_tokens(key))


def _normalized_value(value: Any) -> str:
    """Canonical ``snake_case`` form of a declared string value."""
    if not isinstance(value, str):
        return ""
    return "_".join(_text_tokens(value))


def _joined_stream_chunks(value: str):
    """Yield the folded alphanumeric stream in bounded chunks.

    The stream is the concatenation of folded tokens (separators
    removed), so concatenated spellings (``syntheticdata``,
    ``test-data``) match substring needles. Schwa (ə) is preserved;
    callers check both its a/e impersonations.
    """
    if len(value) <= _FOLD_STREAM_CHARS:
        yield "".join(_text_tokens(value))
        return
    for chunk in _fold_chunks(value):
        yield "".join(re.findall(r"[^\W_]+", chunk, flags=re.UNICODE))


def _joined_stream_contains(value: str, needles: tuple[str, ...]) -> bool:
    """Streaming substring scan of the joined alphanumeric stream.

    Bounded transient memory at any input length: chunked folding
    with a needle-length carry-over, never a token tuple. Schwa
    counts as both a and e (pəper_trading, synthətic).
    """
    carry = ["", ""]
    overlap = max(len(needle) for needle in needles) - 1
    for chunk in _joined_stream_chunks(value):
        for variant, replacement in enumerate(("a", "e")):
            text = carry[variant] + chunk.replace("\u0259", replacement)
            if any(needle in text for needle in needles):
                return True
            carry[variant] = text[-overlap:] if overlap else ""
    return False


def _joined_stream_equals(value: str, target: str) -> bool:
    """Streaming equality of the joined stream against a short target."""
    positions = [0, 0]
    alive = [True, True]
    for chunk in _joined_stream_chunks(value):
        for variant, replacement in enumerate(("a", "e")):
            if not alive[variant]:
                continue
            text = chunk.replace("\u0259", replacement)
            end = positions[variant] + len(text)
            if target[positions[variant] : end] != text:
                alive[variant] = False
            positions[variant] = end
        if not any(alive):
            return False
    return any(
        alive[variant] and positions[variant] == len(target)
        for variant in range(2)
    )


def _non_ascii_count(value: str) -> int:
    """Non-ASCII character count, C-speed via ASCII-encode drop."""
    if value.isascii():
        return 0
    return len(value) - len(value.encode("ascii", "ignore"))


def _structured_string_problem(
    node: Any, free_text_keys: frozenset, non_ascii_only: bool = False
) -> str | None:
    """Pre-fold structured-string gate: "oversized" | "aggregate" | None.

    Run BEFORE any folding scan, so expansion payloads are rejected
    on length/count alone instead of expanding ~18x through repeated
    folding/tokenizing (findings 2Z/3Z):

    - "oversized": a key/structured string exceeds the per-string
      declaration bound (4,096 chars). With ``non_ascii_only``
      (manifest scan, where long ASCII values are legitimate and
      folding cannot expand them), only long non-ASCII strings fail
      this gate; long ASCII strings are scanned streaming.
    - "aggregate": total non-ASCII characters across structured
      keys and string values exceed
      _MAX_AGGREGATE_NON_ASCII_CHARS. Splitting an expander payload
      into max-length strings therefore fails closed on aggregate
      folding-expansion work, not merely per-string length.

    Free-text string values (and lists of strings) under
    ``free_text_keys`` are exempt from both gates and uncounted:
    they are never folded. Structured containers under free-text
    keys are checked normally, and a container aliased under both
    free-text and structured keys is checked in both contexts.
    Counts are charged per expanded occurrence (DAG-memoized
    measurement, capped arithmetic): aliased strings/containers
    expand, they do not hide. Callers run _structure_problem first
    (depth/cycle/byte bounds); standalone deep/cyclic input also
    fails closed here rather than recursing unboundedly.
    """
    cap = _MAX_AGGREGATE_NON_ASCII_CHARS
    memo: dict[tuple[int, bool], int] = {}
    ancestors: set[int] = set()

    def measure(current: Any, exempt: bool, depth: int) -> int:
        """Aggregate non-ASCII count, capped at cap+1.

        Raises _GateProblem("oversized") on the per-string bound.
        """
        if depth > 101:
            raise _GateProblem("oversized")
        if isinstance(current, str):
            if exempt:
                return 0
            if len(current) > _MAX_DECLARATION_CHARS and not (
                non_ascii_only and current.isascii()
            ):
                raise _GateProblem("oversized")
            return _non_ascii_count(current)
        if isinstance(current, Mapping):
            marker = (id(current), exempt)
            cached = memo.get(marker)
            if cached is not None:
                return cached
            if id(current) in ancestors:
                raise _GateProblem("oversized")
            ancestors.add(id(current))
            total = 0
            try:
                for key, value in current.items():
                    if isinstance(key, str):
                        if len(key) > _MAX_DECLARATION_CHARS and not (
                            non_ascii_only and key.isascii()
                        ):
                            raise _GateProblem("oversized")
                        # Keys are always structured (folded for
                        # normalized matching), even inside free-text
                        # containers.
                        total += _non_ascii_count(key)
                        if total > cap:
                            return cap + 1
                    child_exempt = (
                        isinstance(key, str)
                        and len(key) <= _MAX_DECLARATION_CHARS
                        and _normalized_key(key) in free_text_keys
                    )
                    total += measure(value, child_exempt, depth + 1)
                    if total > cap:
                        return cap + 1
            finally:
                ancestors.discard(id(current))
            memo[marker] = total
            return total
        if isinstance(current, (list, tuple, set, frozenset)):
            marker = (id(current), exempt)
            cached = memo.get(marker)
            if cached is not None:
                return cached
            if id(current) in ancestors:
                raise _GateProblem("oversized")
            ancestors.add(id(current))
            total = 0
            try:
                for item in current:
                    # Exemption applies only to immediate free-text
                    # strings; nested containers are structured again.
                    total += measure(
                        item, exempt and isinstance(item, str), depth + 1
                    )
                    if total > cap:
                        return cap + 1
            finally:
                ancestors.discard(id(current))
            memo[marker] = total
            return total
        return 0

    try:
        total = measure(node, False, 0)
    except _GateProblem as exc:
        return str(exc)
    except RecursionError:
        return "oversized"
    return "aggregate" if total > cap else None


class _GateProblem(Exception):
    """Internal: per-string structured-string bound exceeded."""


def _oversized_structured_string(
    node: Any, free_text_keys: frozenset, non_ascii_only: bool = False
) -> bool:
    """True when the pre-fold structured-string gate fails closed.

    Covers both the per-string declaration bound (2Z) and the
    aggregate non-ASCII folding-expansion budget (3Z); see
    _structured_string_problem.
    """
    return (
        _structured_string_problem(node, free_text_keys, non_ascii_only)
        is not None
    )


#: Explicit false forms for a synthetic/eligible marker. Anything else
#: explicit — including empty containers and the empty string — is
#: ambiguous and fails closed.
_SYNTHETIC_FALSE_STRINGS = frozenset(
    {"false", "no", "n", "0", "none", "null", "off"}
)

#: Free-text keys whose *string* values may mention synthetic data
#: without declaring it (e.g. notes="compared to a synthetic
#: baseline"). The exemption is string-only: structured values under
#: these keys are scanned like everything else. Every other string
#: value in a dataset/provenance structure is scanned for a synthetic
#: indication, under any key.
_FREE_TEXT_KEYS = frozenset({"notes", "description"})

#: Source types recognized as declared real (non-synthetic) provenance.
#: Anything else declared as a source_type is unknown and fails closed
#: at promotion gates; the tournament itself only ever produces
#: "local_file" (eligible) or "synthetic" (categorically ineligible).
_RECOGNIZED_SOURCE_TYPES = frozenset(
    {"local_file", "exchange", "public_exchange", "market_data", "real_market_data"}
)

#: Source values that do not identify a specific origin. "mixed" can
#: hide a synthetic component among real ones, so it is ambiguous.
_AMBIGUOUS_SOURCES = frozenset({"", "mixed", "unknown", "none", "null"})

#: Provenance keys where duplicate normalized spellings in one mapping
#: (``source``/``Source``) with differing values are a conflict: the
#: canonical decision must not depend on insertion or JSON
#: serialization order. Synthetic-bearing keys are checked as well.
_DUPLICATE_CHECKED_KEYS = frozenset(
    {
        "source",
        "origin",
        "sources",
        "source_type",
        "data_source",
        "fingerprint",
        "provenance",
        "dataset",
    }
)

#: Whitelist schema for promotion-eligible provenance (contract §10).
#: Keys inventoried from in-repo producers: panel provenance
#: (backtest/panel.py), load_panel merges (tournament/research.py),
#: CLI dataset-from-report (cli.py), plus declaration-extra keys
#: accepted as legitimate in prior review rounds. Any structured key
#: outside this allowlist, at any depth, makes provenance ineligible
#: (ordinary COMPLETED recording is preserved). Values are shape
#: tags validated in _provenance_decision.
_PROVENANCE_SCHEMA = {
    # Canonical declarations.
    "source_type": "source_type",
    "data_source": "source_type",
    "source": "path_string",
    "origin": "string",
    "sources": "sources",
    "fingerprint": "optional_string",
    "synthetic": "marker",
    "is_synthetic": "marker",
    "synthetic_flag": "marker",
    # Declaration extras: string values, substring-scanned; type-shaped
    # keys must additionally carry a recognized source type.
    "data_origin": "string",
    "dataset_source": "string",
    "source_name": "string",
    "origin_source": "string",
    "provider": "string",
    "feed": "string",
    "vendor": "string",
    "channel": "string",
    "generator": "string",
    "venue": "string",
    "kind": "type_string",
    "provenance_type": "type_string",
    "origin_type": "type_string",
    "origin_kind": "type_string",
    "feed_type": "type_string",
    # Panel / file provenance.
    "symbols": "string_list",
    "symbol": "optional_string",
    "rows": "optional_int",
    "rows_by_symbol": "symbol_counts",
    "aligned_rows": "optional_int",
    "timeframe": "optional_string",
    "start_ms": "optional_int",
    "end_ms": "optional_int",
    "alignment": "string",
    "dropped_rows": "symbol_counts",
    "path": "path_string",
    "store_path": "optional_path_string",
    "source_sha256": "string",
    "first_timestamp": "optional_timestamp",
    "last_timestamp": "optional_timestamp",
    # Nested containers and free text.
    "provenance": "container",
    "dataset": "container",
    "notes": "free_text",
    "description": "free_text",
}

#: Keys whose string values may contain non-ASCII (legitimate unicode
#: file paths), provided no synthetic/mixed/unknown marker resemblance
#: after folding. Every other non-ASCII key or string value outside
#: free text fails closed: confusable coverage is a subset, so the
#: schema — not the homoglyph list — is the boundary.
_PATH_LIKE_KEYS = frozenset({"path", "store_path", "source"})

#: Declaration fields whose string values declare data origin and are
#: substring-scanned for synthetic synonyms (contract §11), in addition to
#: the synthetic/mixed/unknown scans applied to every string value.
_DECLARATION_KEYS = frozenset(
    {
        "source",
        "origin",
        "sources",
        "data_origin",
        "dataset_source",
        "source_name",
        "origin_source",
        "provider",
        "feed",
        "vendor",
        "channel",
        "generator",
        "venue",
        "alignment",
        "kind",
        "provenance_type",
        "origin_type",
        "origin_kind",
        "feed_type",
    }
)

#: Synthetic synonyms scanned in declaration-field values. Every
#: enumerated synonym is substring-matched against the folded
#: alphanumeric stream, concatenated spellings included (fakedata,
#: mockdata, dummydata, generateddata, sandboxdata, fakefeed,
#: sandboxed) — the same form already treated as a bypass for
#: syntheticdata. This is deliberately fail-closed: unrelated words
#: containing a synonym (mockingbird, regenerated) also fail closed
#: in declaration fields, because distinguishing declaration from
#: coincidence there is exactly the ambiguity APEX-002 removes.
_SYNTHETIC_SYNONYM_SUBSTRINGS = (
    "simulated",
    "simulator",
    "simulation",
    "artificial",
    "fabricated",
    "testdata",
    "testnet",
    "fake",
    "mock",
    "dummy",
    "generated",
    "sandbox",
)

#: Identity-bearing fields whose cross-level values must agree
#: exactly (contract §12). Declaration-name fields keep normalized
#: agreement; punctuation/case in an identity is the identity.
_EXACT_AGREEMENT_KEYS = frozenset(
    {
        "fingerprint",
        "source_sha256",
        "path",
        "store_path",
        "timeframe",
        "symbol",
    }
)


def _indicates_synthetic_synonym(value: Any) -> bool:
    """True when a declaration value declares simulated origin.

    ``generator="simulated"``, ``provider="fake"``,
    ``data_origin="artificial"``, ``feed="generated"``,
    ``venue="simulator"``, ``test-data``/``testnet``/``sandbox``
    declarations are synthetic declarations in synonym form and fail
    closed identically at every gate (contract §11).
    """
    if not isinstance(value, str):
        return False
    # Joined-stream substring scan (streaming, bounded memory);
    # "test data"/"test-data" joins to the "testdata" needle.
    return _joined_stream_contains(value, _SYNTHETIC_SYNONYM_SUBSTRINGS)


def _synthetic_flag_is_truthy(value: Any) -> bool:
    """Fail-closed truthiness for an explicit ``synthetic`` marker.

    Canonical ``True``/``False`` behave as expected; explicit false forms
    (``"false"``, ``0``, ``"no"``, ``None``, absent) are not synthetic.
    Every other explicit value — ``"true"``, ``1``, ``"yes"``, empty
    containers, the empty string, or any ambiguous marker — is treated
    as synthetic. An explicit synthetic declaration is never ignored on
    type strictness, and a malformed one is never treated as absent.
    """
    if value is None or value is False:
        return False
    if value is True:
        return True
    if isinstance(value, (int, float)):
        # NaN compares unequal to itself; ambiguous markers fail closed.
        return value != 0 or value != value
    if isinstance(value, str):
        return _fold_text(value).strip() not in _SYNTHETIC_FALSE_STRINGS
    # Bytes, containers (empty included), objects, anything else explicit:
    # not an explicit false form, so fail closed.
    return True


def _indicates_synthetic(value: Any) -> bool:
    """True when a string carries a synthetic indication in any form.

    After folding (NFKC, accents, zero-width, case), any occurrence of
    the substring ``synthetic`` in the alphanumeric stream counts:
    ``"synthetic"``, ``"synthetic:seed=1"``, ``"synthetic_data"``,
    concatenated ``"syntheticdata"``, ``"synthetic\\u200bdata"``,
    ``"synthétic"``, and path-like variants. Substring matching is a
    deliberate fail-closed decision: filenames or unrelated words
    containing the substring (``photosynthetic.csv``,
    ``nonsynthetic``) also fail closed outside the free-text
    allowlist, because distinguishing declaration from coincidence in
    provenance fields is exactly the ambiguity APEX-002 removes.
    """
    if not isinstance(value, str):
        return False
    return _joined_stream_contains(value, ("synthetic",))


def _is_synthetic_dataset(dataset: Any, _depth: int = 0, _seen: set | None = None) -> bool:
    """True when dataset provenance explicitly marks synthetic data.

    APEX-002: synthetic evidence is categorically ineligible for
    promotion-eligible status and promotion. Any explicit synthetic
    indication in any form counts: keys and values are folded (NFKC,
    accents, zero-width, camelCase splitting, case) before matching;
    a synthetic-bearing key (``synthetic``, ``isSynthetic``,
    ``synthetic_flag``, ``synthétic``...) with any value that is not an
    explicit false form counts, empty containers included; and every
    string value in the structure — under any key, nested at any
    depth — is scanned for a synthetic indication, except free-text
    ``notes``/``description`` strings. Conflicting declarations
    resolve toward synthetic: a marker anywhere overrides
    synthetic=false / local_file claims. This is the single shared
    function for registry gates and tournament lifecycle capping.
    """
    if _depth > 10:
        # Beyond the verifiable provenance depth: not evidence of a
        # synthetic declaration. _provenance_decision's schema walk
        # independently fails such nesting closed as malformed/too
        # deep, with that reason — never mislabeled synthetic.
        return False
    if isinstance(dataset, str):
        # Bare string inside a nested list, e.g. sources=["synthetic"].
        return _indicates_synthetic(dataset)
    if isinstance(dataset, (list, tuple)):
        if _seen is None:
            _seen = set()
        if id(dataset) in _seen:
            return False
        _seen.add(id(dataset))
        return any(
            _is_synthetic_dataset(item, _depth + 1, _seen) for item in dataset
        )
    if not isinstance(dataset, Mapping):
        return False
    if _seen is None:
        _seen = set()
    if id(dataset) in _seen:
        return False
    _seen.add(id(dataset))
    for key, value in dataset.items():
        normalized_key = _normalized_key(key)
        key_tokens = normalized_key.split("_") if normalized_key else []
        # Synthetic-bearing key in any form (synthetic, isSynthetic,
        # syntheticFlag, synthétic): any non-false value counts.
        if "synthetic" in key_tokens and _synthetic_flag_is_truthy(value):
            return True
        # A key that itself declares synthetic origin with a truthy
        # value, e.g. {"syntheticdata": true} after concatenation.
        if isinstance(key, str) and _joined_stream_contains(
            key, ("synthetic",)
        ) and _synthetic_flag_is_truthy(value):
            return True
        # Every string value is scanned, under any key, except
        # free-text notes/description strings.
        if isinstance(value, str) and normalized_key not in _FREE_TEXT_KEYS:
            if _indicates_synthetic(value):
                return True
        if normalized_key in _FREE_TEXT_KEYS and isinstance(
            value, (list, tuple)
        ) and all(isinstance(item, str) for item in value):
            continue  # free-text list of strings: same exemption
        if isinstance(value, (Mapping, list, tuple)) and _is_synthetic_dataset(
            value, _depth + 1, _seen
        ):
            return True
    return False


@dataclass(frozen=True)
class ProvenanceDecision:
    """Canonical APEX-002 provenance decision (see contract above).

    ``eligible`` is the only promotion-relevant verdict; ``synthetic``
    distinguishes explicit synthetic indication from other
    ineligibility (unknown/malformed/conflicting); ``reason`` is the
    human-readable ineligibility reason or None; ``source_type`` is
    the single declared normalized source type, if any.
    """

    eligible: bool
    synthetic: bool
    reason: str | None
    source_type: str | None = None



#: Structural bounds (contract §13). Legitimate provenance, config,
#: metrics, and manifest nesting is shallow; anything beyond these
#: bounds is unverifiable and fails closed instead of recursing.
#: The byte bound counts expanded UTF-8 string bytes per occurrence:
#: 100 keys aliasing one 200KB string expand to 20MB and fail closed,
#: while a legitimate 4MB expanded config still records.
_MAX_STRUCTURE_DEPTH = 100
_MAX_STRUCTURE_NODES = 100_000
_MAX_STRUCTURE_BYTES = 8_000_000
#: Stored canonical JSON may carry escaping overhead (ensure_ascii
#: \uXXXX is up to 6x the UTF-8 byte count), so the read-back bound
#: is larger than the expanded-byte bound that gated recording.
_MAX_STORED_JSON_BYTES = 64_000_000


def _container_children(node: Any) -> list | None:
    """Children of a container node, or None for a scalar leaf."""
    if isinstance(node, Mapping):
        children: list = []
        for key, value in node.items():
            children.append(key)
            children.append(value)
        return children
    if isinstance(node, (list, tuple, set, frozenset)):
        return list(node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return list(vars(node).values())
    return None


class _StructureProblem(Exception):
    """Internal: structure is cyclic / too deep / too large."""


def _scalar_byte_size(value: Any, memo: dict[int, int]) -> int:
    """UTF-8 byte size of a scalar leaf, memoized by identity.

    Shared (aliased) strings are measured once; the caller charges
    the size at every occurrence, so expansion is bounded even
    though measurement is not repeated.
    """
    if isinstance(value, str):
        size = memo.get(id(value))
        if size is None:
            size = len(value) if value.isascii() else len(
                value.encode("utf-8", "surrogatepass")
            )
            memo[id(value)] = size
        return size
    if isinstance(value, (bytes, bytearray)):
        return len(value)
    return 8


def _expanded_size(node: Any) -> tuple[int, int, int]:
    """Expanded (nodes, bytes, height) of a structure, DAG-memoized.

    Aliased substructures are measured once and charged at every
    occurrence, so a doubling DAG or 500 keys sharing one 200KB
    string is measured in time linear in unique input while its
    expanded size is what the budgets judge. Raises
    _StructureProblem("cyclic" | "too deep" | "too large") as soon
    as a bound is exceeded; arithmetic is capped above the budgets.
    Recursion depth is bounded by _MAX_STRUCTURE_DEPTH + 1 because
    the depth check fires before descending further.
    """
    memo: dict[int, tuple[int, int, int]] = {}
    byte_memo: dict[int, int] = {}
    ancestors: set[int] = set()

    def measure(current: Any, depth: int) -> tuple[int, int, int]:
        if depth > _MAX_STRUCTURE_DEPTH:
            raise _StructureProblem("too deep")
        children = _container_children(current)
        if children is None:
            size = _scalar_byte_size(current, byte_memo)
            if size > _MAX_STRUCTURE_BYTES:
                raise _StructureProblem("too large")
            return (1, size, 0)
        if id(current) in ancestors:
            raise _StructureProblem("cyclic")
        cached = memo.get(id(current))
        if cached is not None:
            if depth + cached[2] > _MAX_STRUCTURE_DEPTH:
                raise _StructureProblem("too deep")
            return cached
        ancestors.add(id(current))
        nodes = 1
        total_bytes = 2
        height = 0
        try:
            for child in children:
                child_nodes, child_bytes, child_height = measure(
                    child, depth + 1
                )
                nodes += child_nodes
                total_bytes += child_bytes
                height = max(height, child_height + 1)
                if (
                    nodes > _MAX_STRUCTURE_NODES
                    or total_bytes > _MAX_STRUCTURE_BYTES
                ):
                    raise _StructureProblem("too large")
        finally:
            ancestors.discard(id(current))
        result = (nodes, total_bytes, height)
        memo[id(current)] = result
        return result

    return measure(node, 0)


def _structure_problem(node: Any) -> str | None:
    """Cycle/depth/expanded-size check (contract §13).

    Returns "cyclic", "too deep", "too large", or None. "Too large"
    covers both the expanded node budget and the expanded byte
    budget (string bytes counted per occurrence, so aliased strings
    cannot amplify scan time or stored size past the bound).
    """
    try:
        _expanded_size(node)
    except _StructureProblem as exc:
        return str(exc)
    return None


def _expanded_node_count(node: Any) -> int:
    """Expanded node count, capped above the budget.

    Caller must have excluded cycles/depth/byte problems via
    _structure_problem; on such structures this returns the cap.
    """
    try:
        return _expanded_size(node)[0]
    except _StructureProblem:
        return _MAX_STRUCTURE_NODES + 1


def _contains_cycle(node: Any) -> bool:
    """True when a structure contains a reference cycle (contract §13)."""
    return _structure_problem(node) == "cyclic"


def _provenance_decision(dataset: Any) -> ProvenanceDecision:
    """THE canonical provenance decision for every APEX-002 gate.

    Recording a promotion-eligible status, evidence qualification,
    promotion, best-run selection, and tournament lifecycle capping
    all consume this decision; none re-normalizes or reinterprets
    provenance. Synthetic, conflicting, malformed, and
    unknown/ambiguous provenance are ineligible. Ordinary
    COMPLETED/REJECTED recording is unaffected, so historical and
    synthetic records are preserved — they simply can never be
    certified. Caller attestation limits remain (a caller can lie
    about a local file); what is enforced is that no explicit,
    conflicting, malformed, or unknown declaration slips through on
    form.
    """

    problem = _structure_problem(dataset)
    if problem is not None:
        return ProvenanceDecision(
            False,
            False,
            f"dataset provenance is {problem} and malformed "
            "(excessive nesting/size cannot be verified clean)",
        )
    gate_problem = _structured_string_problem(dataset, _FREE_TEXT_KEYS)
    if gate_problem is not None:
        # Length/aggregate gate before any folding (contract §13,
        # findings 2Z/3Z): a long declaration value, or an aggregate
        # non-ASCII payload split into max-length strings, is
        # malformed/ineligible on length/count alone; its folding
        # expansion is never materialized.
        if gate_problem == "aggregate":
            reason = (
                "dataset provenance is malformed: aggregate non-ASCII "
                "declaration chars exceed "
                f"{_MAX_AGGREGATE_NON_ASCII_CHARS} "
                "(folding-expansion budget)"
            )
        else:
            reason = (
                "dataset provenance is malformed: declaration string "
                f"exceeds {_MAX_DECLARATION_CHARS} chars"
            )
        return ProvenanceDecision(False, False, reason)
    if _is_synthetic_dataset(dataset):
        return ProvenanceDecision(False, True, "dataset is synthetic")
    if not isinstance(dataset, Mapping) or not dataset:
        return ProvenanceDecision(
            False, False, "dataset provenance is missing or malformed"
        )
    declared_source_types: set[str] = set()
    declared_sources: set[str] = set()
    declared_values: dict[str, set[str]] = {}
    malformed: list[str] = []
    conflicts: list[str] = []

    def _scan_string(value: str, key_name: str) -> None:
        """Ambiguous-token and non-ASCII scan for one string value."""
        if _joined_stream_contains(value, ("mixed", "unknown")):
            conflicts.append(
                f"{key_name} declaration {value!r} is ambiguous"
            )
        if key_name in _DECLARATION_KEYS and _indicates_synthetic_synonym(
            value
        ):
            conflicts.append(
                f"{key_name} declaration {value!r} declares simulated "
                "origin (synthetic synonym)"
            )
        if not value.isascii() and key_name not in _PATH_LIKE_KEYS:
            malformed.append(
                f"{key_name} contains non-ASCII outside a path-like field"
            )

    def declare_source(value: Any, key_name: str) -> None:
        if not isinstance(value, str):
            malformed.append(f"{key_name} is not a string")
            return
        normalized = _normalized_value(value)
        if normalized in _AMBIGUOUS_SOURCES:
            # Ambiguous source (mixed/unknown/empty) can hide a
            # synthetic component; it disqualifies regardless of any
            # recognized source_type declared alongside it.
            conflicts.append(
                f"{key_name} declaration {value!r} is ambiguous"
            )
        else:
            declared_sources.add(normalized)

    def _check_shape(key_name: str, value: Any) -> None:
        """Whitelist value-shape validation (contract \u00a710)."""
        shape = _PROVENANCE_SCHEMA[key_name]
        if shape == "marker":
            return  # truthiness handled by the synthetic scan
        if shape == "free_text":
            if isinstance(value, str) or (
                isinstance(value, (list, tuple))
                and all(isinstance(item, str) for item in value)
            ):
                return
            if isinstance(value, Mapping):
                return  # structured free text is walked/schema-checked
            malformed.append(
                f"{key_name} is not free text or a mapping"
            )
            return
        if shape == "container":
            if isinstance(value, Mapping):
                return
            if isinstance(value, (list, tuple)) and all(
                isinstance(item, Mapping) for item in value
            ):
                return
            malformed.append(
                f"{key_name} is not a mapping or list of mappings"
            )
            return
        if shape == "sources":
            if not isinstance(value, (list, tuple)) or not all(
                isinstance(item, (str, Mapping)) for item in value
            ):
                malformed.append("sources is not a list of declarations")
            else:
                for item in value:
                    if isinstance(item, str):
                        declare_source(item, "sources")
                        _scan_string(item, "sources")
            return
        if shape == "symbol_counts":
            if not isinstance(value, Mapping) or not all(
                isinstance(k, str)
                and isinstance(v, int)
                and not isinstance(v, bool)
                for k, v in value.items()
            ):
                malformed.append(f"{key_name} is not a symbol-to-count mapping")
            else:
                for symbol in value:
                    _scan_string(symbol, key_name)
            return
        if shape == "string_list":
            if not isinstance(value, (list, tuple)) or not all(
                isinstance(item, str) for item in value
            ):
                malformed.append(f"{key_name} is not a list of strings")
            else:
                for item in value:
                    _scan_string(item, key_name)
            return
        if shape == "optional_int":
            if value is not None and (
                not isinstance(value, int) or isinstance(value, bool)
            ):
                malformed.append(f"{key_name} is not an integer")
            return
        if shape == "optional_timestamp":
            if value is not None and not isinstance(value, (str, int)):
                malformed.append(f"{key_name} is not a timestamp")
            elif isinstance(value, str):
                _scan_string(value, key_name)
            return
        # Remaining shapes are string-valued.
        if value is None and shape.startswith("optional_"):
            return
        if not isinstance(value, str) or (
            shape in {"source_type", "type_string"} and not value.strip()
        ):
            malformed.append(f"{key_name} is not a non-empty string")
            return
        _scan_string(value, key_name)
        if shape == "source_type":
            declared_source_types.add(_normalized_value(value))
        elif shape == "type_string":
            if _normalized_value(value) not in _RECOGNIZED_SOURCE_TYPES:
                conflicts.append(
                    f"{key_name} declaration {value!r} is not a recognized type"
                )
        if key_name in {"source", "origin"}:
            declare_source(value, key_name)

    def walk(
        node: Any, depth: int, seen: set, bare_scalar_ok: bool = False
    ) -> None:
        if depth > 10:
            malformed.append("provenance nested too deeply to verify")
            return
        if isinstance(node, (list, tuple)):
            if id(node) in seen:
                return
            seen.add(id(node))
            for item in node:
                # Bare scalars are only legitimate as immediate items
                # of shape-validated string lists (sources/symbols/
                # free text), where _check_shape already scanned
                # them. Everywhere else — provenance/dataset
                # containers above all — a bare scalar is an
                # unscanned declaration and fails closed.
                walk(item, depth + 1, seen, bare_scalar_ok)
            return
        if not isinstance(node, Mapping):
            if not bare_scalar_ok:
                malformed.append(
                    "bare scalar in provenance container is malformed"
                )
            return
        if id(node) in seen:
            return
        seen.add(id(node))
        # Duplicate keys that normalize to the same key (source/Source,
        # data_origin/DataOrigin) with differing values are a
        # conflict, for every key: the verdict must not depend on
        # insertion or JSON serialization order. Duplicates that
        # agree are fine.
        seen_keys: dict[str, str] = {}
        for key, value in node.items():
            normalized_key = _normalized_key(key)
            try:
                canonical = _canonical(value)
            except (TypeError, ValueError):
                canonical = "<unverifiable>"
            previous = seen_keys.setdefault(normalized_key, canonical)
            if previous != canonical:
                conflicts.append(
                    f"duplicate {normalized_key} declarations conflict"
                )
        for key, value in node.items():
            normalized_key = _normalized_key(key)
            # Whitelist schema: non-ASCII keys, non-string keys, and
            # structured keys outside the allowlist are ineligible,
            # at any depth. Symbol-keyed count maps are shape-checked
            # as a unit and not walked as provenance mappings.
            if not isinstance(key, str) or not key.isascii():
                malformed.append(f"provenance key {key!r} is not ASCII text")
                continue
            if normalized_key not in _PROVENANCE_SCHEMA:
                malformed.append(
                    f"provenance key {normalized_key!r} is outside the "
                    "recognized schema"
                )
                continue
            _check_shape(normalized_key, value)
            shape = _PROVENANCE_SCHEMA[normalized_key]
            # Cross-level agreement: every allowlisted declaration
            # key must carry one value across the whole structure.
            # Containers and free text are exempt (contents are
            # checked recursively); markers are handled by the
            # synthetic scan; None optional values do not declare.
            if shape not in {"container", "free_text", "marker"} and (
                value is not None
            ):
                if isinstance(value, str) and (
                    normalized_key in _EXACT_AGREEMENT_KEYS
                ):
                    # Identity-bearing field: exact agreement only.
                    canonical_value = value
                elif isinstance(value, str):
                    canonical_value = _normalized_value(value)
                else:
                    try:
                        canonical_value = _canonical(value)
                    except (TypeError, ValueError):
                        canonical_value = "<unverifiable>"
                values = declared_values.setdefault(normalized_key, set())
                values.add(canonical_value)
                if len(values) > 1:
                    conflicts.append(
                        f"{normalized_key} declarations conflict across "
                        "provenance levels: " + ", ".join(sorted(values))
                    )
            if shape == "symbol_counts":
                continue
            if isinstance(value, (Mapping, list, tuple)):
                walk(
                    value,
                    depth + 1,
                    seen,
                    bare_scalar_ok=shape
                    in {"sources", "string_list", "free_text"},
                )

    walk(dataset, 0, set())
    if malformed:
        return ProvenanceDecision(
            False,
            False,
            "dataset provenance is malformed: "
            + "; ".join(sorted(set(malformed))),
        )
    if len(declared_sources) > 1:
        conflicts.append(
            "source declarations conflict: "
            + ", ".join(sorted(declared_sources))
        )
    if conflicts:
        return ProvenanceDecision(
            False,
            False,
            "dataset provenance declarations conflict or are ambiguous: "
            + "; ".join(sorted(set(conflicts))),
        )
    if len(declared_source_types) > 1:
        return ProvenanceDecision(
            False,
            False,
            "dataset provenance declarations conflict: "
            + ", ".join(sorted(declared_source_types)),
        )
    if declared_source_types:
        declared = next(iter(declared_source_types))
        if declared not in _RECOGNIZED_SOURCE_TYPES:
            return ProvenanceDecision(
                False, False, f"dataset source_type {declared!r} is unknown", declared
            )
        return ProvenanceDecision(True, False, None, declared)
    # Structured panel provenance: a specific named source plus a
    # fingerprint positively declares origin without a source_type.
    # Keys are matched in normalized form (source/fingerprint in any
    # case/camelCase/unicode spelling).
    by_normalized_key = {
        _normalized_key(key): value for key, value in dataset.items()
    }
    source = by_normalized_key.get("source")
    fingerprint = by_normalized_key.get("fingerprint")
    if (
        isinstance(source, str)
        and _normalized_value(source) not in _AMBIGUOUS_SOURCES
        and isinstance(fingerprint, str)
        and fingerprint.strip()
    ):
        return ProvenanceDecision(True, False, None)
    return ProvenanceDecision(
        False, False, "dataset provenance is unknown or ambiguous"
    )


#: Free-text manifest fields that may mention PAPER_TRADING without
#: claiming it (reasons/requirements prose generated by the cycle).
_MANIFEST_FREE_TEXT_KEYS = frozenset(
    {
        "notes",
        "description",
        "lifecycle_cap_reason",
        "promotion_requirements",
        "rejection_reason",
        "resume_rejected_reason",
        "failure_reason",
    }
)

#: Known lifecycle/status schema values a genuine tournament manifest
#: can carry in lifecycle-claim fields. Anything else in those fields
#: refuses resume (fresh attempt), including paper-trading variants.
_KNOWN_LIFECYCLE_VALUES = frozenset(
    {
        "rejected",
        "conditionally_accepted",
        "approved_for_review",
        "in_validation",
        "completed",
        "failed",
        "running",
    }
)

#: Keys whose string value must be a known lifecycle schema value.
_LIFECYCLE_CLAIM_KEYS = frozenset(
    {
        "lifecycle",
        "life_cycle",
        "lifecycle_status",
        "promotion_status",
        "current_status",
        "target_status",
    }
)


def _manifest_claims_paper_trading(
    node: Any,
    _depth: int = 0,
    _seen: set | None = None,
    _value_seen: set | None = None,
) -> bool:
    """Canonical resume-claim decision under the contract above (§9).

    True when a manifest structure claims paper-trading status, in
    any structured position: a string value normalizing exactly to
    paper_trading under any key (promotion_status, stage,
    promotion.next, status.value...) except free-text reason fields;
    a lifecycle-claim field carrying anything but a known schema
    value; a status/state/stage/promotion value containing the
    paper+trading token pair; or a truthy key whose folded tokens
    contain paper + trading/trade (paper_trading_eligible,
    eligibleForPaperTrading, canPaperTrade, confusable spellings).
    Free text mentioning PAPER_TRADING is not a claim. Tournament
    resume consumes this decision and does not reinterpret claims.
    """
    if _depth == 0 and _seen is None and _value_seen is None:
        # Contract §13 byte bound: an oversized/cyclic/deep manifest
        # (e.g. 500 keys aliasing one 200KB string) refuses resume
        # before any per-occurrence folding scan.
        if _structure_problem(node) is not None:
            return True
        # Length gate before any folding (finding 2Z): a long
        # structured manifest string refuses resume on length alone.
        if _oversized_structured_string(
            node, _MANIFEST_FREE_TEXT_KEYS, non_ascii_only=True
        ):
            return True
    if _depth > 20:
        return True
    if isinstance(node, (list, tuple, set, frozenset)):
        if _seen is None:
            _seen = set()
        if _value_seen is None:
            _value_seen = set()
        if id(node) in _seen:
            return False
        _seen.add(id(node))
        return any(
            _manifest_claims_paper_trading(
                item, _depth + 1, _seen, _value_seen
            )
            for item in node
        )
    if not isinstance(node, Mapping):
        return False
    if _seen is None:
        _seen = set()
    if _value_seen is None:
        _value_seen = set()
    if id(node) in _seen:
        return False
    _seen.add(id(node))
    for key, value in node.items():
        normalized_key = _normalized_key(key)
        key_tokens = normalized_key.split("_") if normalized_key else []
        if normalized_key not in _MANIFEST_FREE_TEXT_KEYS:
            # Exact paper_trading value anywhere structured is a
            # claim, whatever key carries it.
            if _value_claims_paper_trading(
                value, _seen=_value_seen
            ):
                return True
            # Lifecycle-claim fields must match the known schema.
            # A non-string value (bool/int/list/dict/None) is still a
            # lifecycle claim (C-F3): it cannot match the schema, so
            # it refuses resume rather than being ignored.
            if normalized_key in _LIFECYCLE_CLAIM_KEYS:
                if not isinstance(value, str) or (
                    _normalized_value(value) not in _KNOWN_LIFECYCLE_VALUES
                ):
                    return True
            # Status/stage/promotion values containing the
            # paper+trading pair (paper_trading_pending...) claim it.
            if (
                normalized_key in {"status", "state", "stage", "promotion"}
                or normalized_key.endswith("_status")
                or normalized_key.endswith("_stage")
            ) and isinstance(value, str):
                if _joined_stream_contains(
                    value, ("papertrading", "papertrade")
                ):
                    return True
        # Any truthy paper+trading/trade key is an eligibility claim,
        # whatever its exact spelling or word order.
        if (
            (
                "paper" in key_tokens
                and ("trading" in key_tokens or "trade" in key_tokens)
            )
            or (
                isinstance(key, str)
                and _joined_stream_contains(
                    key, ("papertrading", "papertrade")
                )
            )
        ) and _synthetic_flag_is_truthy(value):
            return True
        if isinstance(value, (Mapping, list, tuple, set, frozenset)) and (
            _manifest_claims_paper_trading(
                value, _depth + 1, _seen, _value_seen
            )
        ):
            return True
    return False


def _value_claims_paper_trading(
    value: Any, _depth: int = 0, _seen: set | None = None
) -> bool:
    """True when a value claims paper trading, in any structured form.

    Exact paper_trading string (canonical folding, confusables
    included), list/set forms, and nested mapping forms under any
    key (promotion.next, status.value, ...). Iterative with a
    memoized visited-set (contract §13): deep structures refuse
    (True) past the depth bound and aliased DAGs cost linear time.
    """
    if _seen is None:
        if _structure_problem(value) is not None:
            return True
        if _oversized_structured_string(
            value, _MANIFEST_FREE_TEXT_KEYS, non_ascii_only=True
        ):
            return True
        _seen = set()
    stack: list[tuple[Any, int]] = [(value, _depth)]
    while stack:
        current, depth = stack.pop()
        if depth > 20:
            return True
        if isinstance(current, str):
            if _normalized_value(current) == "paper_trading" or (
                _joined_stream_equals(current, "papertrading")
            ):
                return True
            continue
        if isinstance(current, (list, tuple, set, frozenset)):
            if id(current) in _seen:
                continue
            _seen.add(id(current))
            stack.extend((item, depth + 1) for item in current)
            continue
        if isinstance(current, Mapping):
            if id(current) in _seen:
                continue
            _seen.add(id(current))
            stack.extend(
                (item, depth + 1)
                for key, item in current.items()
                if _normalized_key(key) not in _MANIFEST_FREE_TEXT_KEYS
            )
    return False


def _identity_key(value: str) -> str:
    """Normalize an attested identity for separation-of-duties comparison.

    Separation enforces distinct strings, not distinct humans (see module
    docstring); normalization just removes the cheapest disguises.
    """
    return _fold_text(value).strip()


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _json_default(value: Any) -> Any:
    if isinstance(value, (Path,)):
        return str(value)
    if isinstance(value, (datetime,)):
        return value.isoformat()
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=str)
    if hasattr(value, "tolist"):
        try:
            return value.tolist()
        except Exception:
            pass
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    return str(value)


def _canonical(value: Any) -> str:
    # Contract §13: never let json.dumps recurse into a deep, cyclic,
    # or exponentially-expanding DAG structure.
    problem = _structure_problem(value)
    if problem is not None:
        raise ValueError(f"structure is {problem} and cannot be canonicalized")
    if _expanded_node_count(value) > _MAX_STRUCTURE_NODES:
        raise ValueError("structure expands beyond the node budget")
    canonical = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        default=_json_default,
        allow_nan=False,
    )
    if len(canonical) > _MAX_STORED_JSON_BYTES:
        # Escaping/custom-default expansion cannot produce an
        # unbounded stored record either (contract §13).
        raise ValueError("canonical form expands beyond the byte budget")
    return canonical


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def detect_code_version() -> str:
    """Return a human/code traceable version string.

    ``APEX_CODE_VERSION`` wins for packaging or CI builds. Otherwise the package
    version is used and, when this checkout is a git repository, the short commit
    is appended so a run can be traced to a source revision.
    """

    override = os.environ.get("APEX_CODE_VERSION")
    if override:
        return override
    try:
        from .version import __version__

        version = str(__version__)
    except Exception:
        version = "unknown"
    repo = Path(__file__).resolve().parent.parent.parent
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--short=8", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if proc.returncode == 0:
            commit = proc.stdout.strip()
            if commit:
                return f"{version}+{commit}"
    except (OSError, subprocess.SubprocessError):
        pass
    return version


def _jsonable(
    value: Any,
    _ancestors: frozenset = frozenset(),
    _depth: int = 0,
    _budget: list | None = None,
) -> Any:
    # Cyclic, excessively deep, or exponentially-expanding structures
    # cannot be stored as JSON: fail cleanly with RegistryError
    # instead of recursing to RecursionError or expanding a doubling
    # DAG (contract §13). Recursion here is depth-capped at
    # _MAX_STRUCTURE_DEPTH, so the call stack stays bounded; the node
    # budget bounds total expansion. Shared acyclic substructures
    # within budget are duplicated, not cycles.
    if _budget is None:
        _budget = [_MAX_STRUCTURE_NODES, _MAX_STRUCTURE_BYTES]
    _budget[0] -= 1
    if isinstance(value, (str, bytes, bytearray)):
        # Expanded string bytes count per occurrence (contract §13):
        # aliased strings cannot amplify stored size past the bound.
        _budget[1] -= _scalar_byte_size(value, {})
    if _budget[0] < 0 or _budget[1] < 0:
        raise RegistryError(
            "structure expands beyond the node/byte budget and cannot "
            "be recorded as JSON"
        )
    if _depth > _MAX_STRUCTURE_DEPTH:
        raise RegistryError(
            "structure is nested too deeply to record as JSON "
            f"(bound {_MAX_STRUCTURE_DEPTH})"
        )
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        value = vars(value)
    if isinstance(value, Mapping):
        if id(value) in _ancestors:
            raise RegistryError(
                "cyclic structure cannot be recorded as JSON"
            )
        ancestors = _ancestors | {id(value)}
        return {
            str(key): _jsonable(item, ancestors, _depth + 1, _budget)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        if id(value) in _ancestors:
            raise RegistryError(
                "cyclic structure cannot be recorded as JSON"
            )
        ancestors = _ancestors | {id(value)}
        return [
            _jsonable(item, ancestors, _depth + 1, _budget)
            for item in value
        ]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    # Array-like leaves expand via tolist() in _json_default: charge
    # their expanded size before conversion allocates it.
    nbytes = getattr(value, "nbytes", None)
    if isinstance(nbytes, int) and nbytes > _budget[1]:
        raise RegistryError(
            "structure expands beyond the byte budget and cannot be "
            "recorded as JSON"
        )
    converted = _json_default(value)
    if isinstance(converted, (str, bytes, bytearray, list, tuple, Mapping)):
        return _jsonable(converted, _ancestors, _depth + 1, _budget)
    return converted


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    experiment_id: str
    experiment_name: str
    created_at: str
    status: str
    config: dict[str, Any]
    config_hash: str
    dataset: dict[str, Any]
    dataset_fingerprint: str
    code_version: str
    metrics: dict[str, Any]
    metrics_hash: str
    notes: str
    seed: int | None
    parent_run_id: str | None
    attempt: int
    identity_hash: str
    recorded_by: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "experiment_id": self.experiment_id,
            "experiment_name": self.experiment_name,
            "created_at": self.created_at,
            "status": self.status,
            "config": self.config,
            "config_hash": self.config_hash,
            "dataset": self.dataset,
            "dataset_fingerprint": self.dataset_fingerprint,
            "code_version": self.code_version,
            "metrics": self.metrics,
            "metrics_hash": self.metrics_hash,
            "notes": self.notes,
            "seed": self.seed,
            "parent_run_id": self.parent_run_id,
            "attempt": self.attempt,
            "identity_hash": self.identity_hash,
            "recorded_by": self.recorded_by,
        }

    def __getitem__(self, key: str) -> Any:
        return self.to_dict()[key]


@dataclass(frozen=True)
class Promotion:
    run_id: str
    approved_by: str
    approval_ref: str
    reason: str
    created_at: str


def _normalize_dataset(value: Any) -> tuple[dict[str, Any], str]:
    provenance = None
    if hasattr(value, "provenance"):
        provenance = value.provenance
    elif hasattr(value, "to_provenance"):
        provenance = value.to_provenance()
    elif isinstance(value, Mapping):
        provenance = value

    if provenance is None:
        raise RegistryError("dataset provenance must include a panel mapping or Panel.provenance")
    if hasattr(provenance, "to_dict"):
        provenance = provenance.to_dict()
    if not isinstance(provenance, Mapping):
        raise RegistryError("dataset provenance must be a mapping")

    dataset = _jsonable(dict(provenance))
    fingerprint = str(dataset.get("fingerprint") or "").strip()
    if not fingerprint:
        fingerprint = _sha256(
            _canonical(
                {
                    key: dataset.get(key)
                    for key in (
                        "source",
                        "symbols",
                        "timeframe",
                        "start_ms",
                        "end_ms",
                        "rows",
                        "alignment",
                    )
                }
            )
        )
        dataset["fingerprint"] = fingerprint
    return dataset, fingerprint


def _validate_metrics(metrics: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(metrics, Mapping):
        raise RegistryError("metrics must be a mapping")
    result = _jsonable(dict(metrics))
    try:
        _canonical(result)
    except (TypeError, ValueError) as exc:
        raise RegistryError(f"metrics are not JSON serializable: {exc}") from exc
    return result


def _loads_stored_json(value: Any, field: str) -> Any:
    """Parse stored registry JSON, failing cleanly (contract §13).

    Legacy/direct-DB rows can carry JSON nested far beyond what the
    record path would ever write, or oversized payloads. Read paths
    surface RegistryError — never RecursionError, never an unbounded
    parse — and the historical row is preserved unmodified.
    """
    if isinstance(value, (bytes, bytearray)):
        size = len(value)
    elif isinstance(value, str):
        size = len(value)
    else:
        raise RegistryError(f"stored {field} is not JSON text")
    if size > _MAX_STORED_JSON_BYTES:
        raise RegistryError(
            f"stored {field} exceeds the {_MAX_STORED_JSON_BYTES}-byte "
            "bound and cannot be read safely"
        )
    try:
        return json.loads(value)
    except (RecursionError, TypeError, ValueError) as exc:
        raise RegistryError(
            f"stored {field} is unreadable (deep or malformed JSON): {exc}"
        ) from exc


class ExperimentRegistry:
    """SQLite-backed experiment registry with append-only run records."""

    def __init__(
        self,
        path: str | os.PathLike[str] = "data/apex_registry.sqlite3",
        *,
        read_only: bool = False,
        immutable: bool | None = None,
    ) -> None:
        """Open the registry.

        With ``read_only=True`` the database is opened through a SQLite
        ``mode=ro`` URI: no parent directory, database, schema, WAL, or
        journal state is created, and a missing registry raises
        :class:`RegistryError` instead of being created. This is the only
        mode read paths (e.g. the local API) may use.

        ``immutable`` only applies with ``read_only=True``. Plain
        ``mode=ro`` on a WAL database still creates ``-shm``/``-wal``
        sidecar files, while ``immutable=1`` creates nothing but ignores
        any hot WAL/journal, so it is only safe when no sidecar holds
        uncheckpointed data. The default (``None``) therefore selects
        ``immutable=1`` exactly when no non-empty ``-wal``/``-journal``
        sidecar exists, and falls back to WAL-aware ``mode=ro`` otherwise.
        Pass ``immutable=False`` to force the WAL-aware open (used to
        re-read consistently if a writer raced an immutable read).

        Residual (L1), precisely: the ``immutable=1`` open creates
        nothing. The WAL-aware ``mode=ro`` open never modifies database
        or WAL bytes (or mtimes), but SQLite may create or recreate the
        ``-shm`` sidecar beside the registry file — observed as a
        persistent 32768-byte ``-shm`` when a hot WAL had none
        (crash-copy state) — and beside a stray empty ``-journal`` it
        may also create an empty ``-wal``. So a read in hot-sidecar
        states is data-read-only, not filesystem-pure, and may fail
        where the registry directory is not writable.

        The path is resolved once before the sidecar check (M1): the
        check, the open, and any sidecar SQLite creates all refer to
        the resolved target, never to a symlink pointing at it —
        checking beside the link would miss the target's hot WAL,
        select ``immutable=1``, and silently serve stale data.

        ``read_only`` and ``immutable`` must be real ``bool``\\ s (or
        ``None`` for ``immutable``): a truthy string such as
        ``"false"`` raises :class:`RegistryError` rather than being
        coerced, in either direction.
        """
        if not isinstance(read_only, bool):
            raise RegistryError(f"read_only must be a bool, got {read_only!r}")
        if immutable is not None and not isinstance(immutable, bool):
            raise RegistryError(f"immutable must be a bool or None, got {immutable!r}")
        self.path = Path(path)
        self.read_only = read_only
        self.opened_immutable = False
        if immutable is not None and not read_only:
            raise RegistryError("immutable is only meaningful with read_only=True")
        if read_only:
            if str(self.path) == ":memory:":
                raise RegistryError("read_only registry requires an existing file path")
            if not self.path.is_file():
                raise RegistryError(f"registry does not exist: {self.path}")
            resolved = self.path.resolve()
            if immutable is None:
                wal = Path(f"{resolved}-wal")
                journal = Path(f"{resolved}-journal")
                hot_sidecar = (wal.is_file() and wal.stat().st_size > 0) or journal.exists()
                immutable = not hot_sidecar
            self.opened_immutable = immutable
            from urllib.parse import quote

            uri = f"file:{quote(str(resolved))}?mode=ro"
            if self.opened_immutable:
                uri += "&immutable=1"
            self._conn = sqlite3.connect(uri, uri=True)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA query_only = ON")
            return
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if str(self.path) != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
        self._create_schema()

    def _create_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS experiments (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL DEFAULT '',
                owner TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
                created_at TEXT NOT NULL,
                status TEXT NOT NULL,
                config_json TEXT NOT NULL,
                config_hash TEXT NOT NULL,
                dataset_json TEXT NOT NULL,
                dataset_fingerprint TEXT NOT NULL,
                code_version TEXT NOT NULL,
                metrics_json TEXT NOT NULL,
                metrics_hash TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                seed INTEGER,
                parent_run_id TEXT REFERENCES runs(run_id),
                attempt INTEGER NOT NULL,
                identity_hash TEXT NOT NULL,
                recorded_by TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_runs_experiment
                ON runs(experiment_id, created_at, attempt);
            CREATE INDEX IF NOT EXISTS idx_runs_identity
                ON runs(identity_hash, attempt);

            CREATE TABLE IF NOT EXISTS promotions (
                run_id TEXT PRIMARY KEY REFERENCES runs(run_id) ON DELETE CASCADE,
                approved_by TEXT NOT NULL,
                approval_ref TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT REFERENCES runs(run_id) ON DELETE CASCADE,
                event TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        # Migration: registries created before recorded_by existed gain the
        # column with NULLs. Legacy rows keep recorded_by NULL and therefore
        # cannot be promoted (fail closed) until re-recorded with provenance.
        columns = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(runs)").fetchall()
        }
        if "recorded_by" not in columns:
            self._conn.execute("ALTER TABLE runs ADD COLUMN recorded_by TEXT")
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "ExperimentRegistry":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Experiments
    # ------------------------------------------------------------------
    def create_experiment(
        self,
        name: str,
        description: str = "",
        owner: str = "",
    ) -> str:
        if not name or not name.strip():
            raise RegistryError("experiment name must be non-empty")
        try:
            experiment_id = str(uuid.uuid4())
            self._conn.execute(
                "INSERT INTO experiments(id, name, description, owner, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (experiment_id, name.strip(), description, owner, utcnow()),
            )
            self._conn.commit()
            return experiment_id
        except sqlite3.IntegrityError as exc:
            raise ExperimentExists(f"experiment already exists: {name}") from exc
        except sqlite3.OperationalError as exc:
            # N4: a write through a read-only registry is a RegistryError,
            # not a raw sqlite3 error (record_run/promote already wrap
            # their write paths the same way). No mutation has occurred.
            self._conn.rollback()
            if self.read_only:
                raise RegistryError(
                    f"registry is read-only; cannot create experiment: {exc}"
                ) from exc
            raise

    def ensure_experiment(
        self,
        name: str,
        description: str = "",
        owner: str = "",
    ) -> str:
        row = self._conn.execute(
            "SELECT id FROM experiments WHERE name = ?", (name.strip(),)
        ).fetchone()
        if row is not None:
            return str(row["id"])
        return self.create_experiment(name, description=description, owner=owner)

    def experiment_id(self, name: str) -> str:
        row = self._conn.execute(
            "SELECT id FROM experiments WHERE name = ?", (name.strip(),)
        ).fetchone()
        if row is None:
            raise ExperimentNotFound(f"unknown experiment: {name}")
        return str(row["id"])

    def get_experiment(self, name_or_id: str) -> dict[str, Any]:
        row = self._conn.execute(
            "SELECT * FROM experiments WHERE id = ? OR name = ?",
            (name_or_id, name_or_id),
        ).fetchone()
        if row is None:
            raise ExperimentNotFound(f"unknown experiment: {name_or_id}")
        return dict(row)

    # ------------------------------------------------------------------
    # Runs
    # ------------------------------------------------------------------
    def record_run(
        self,
        experiment_id: str,
        *,
        config: Mapping[str, Any],
        metrics: Mapping[str, Any],
        dataset: Any,
        status: str = "COMPLETED",
        notes: str = "",
        code_version: str | None = None,
        seed: int | None = None,
        parent_run_id: str | None = None,
        run_id: str | None = None,
        created_at: str | None = None,
        recorded_by: str | None = None,
    ) -> str:
        """Record an immutable run and return its run id.

        If ``run_id`` is omitted, the id is derived from the experiment,
        canonical configuration hash, dataset fingerprint, code version, seed,
        parent run, and the next attempt number. Repeating the same record
        therefore creates a new immutable attempt rather than overwriting the
        prior one. An explicit ``run_id`` that already exists is rejected.
        """

        if not isinstance(config, Mapping):
            raise RegistryError("config must be a mapping")
        if not isinstance(experiment_id, str) or not experiment_id.strip():
            raise RegistryError("experiment_id must be a non-empty string")
        if run_id is not None and (not isinstance(run_id, str) or not run_id.strip()):
            raise RegistryError("run_id must be a non-empty string when provided")
        if parent_run_id is not None and (
            not isinstance(parent_run_id, str) or not parent_run_id.strip()
        ):
            raise RegistryError("parent_run_id must be a non-empty string when provided")
        if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
            raise RegistryError("seed must be an integer when provided")
        if (
            not isinstance(status, str)
            or len(status) > 64
            or status.strip().upper() not in RUN_STATUSES
        ):
            raise RegistryError(
                f"unknown run status {status!r:.80}; expected one of {sorted(RUN_STATUSES)}"
            )
        status = status.strip().upper()
        if recorded_by is not None:
            if not isinstance(recorded_by, str):
                raise RegistryError("recorded_by must be a string")
            recorded_by = recorded_by.strip() or None
        experiment = self.get_experiment(experiment_id)
        experiment_id = str(experiment["id"])

        config_dict = _jsonable(dict(config))
        metrics_dict = _validate_metrics(metrics)
        if status in PROMOTION_ELIGIBLE_STATUSES:
            # A promotion-eligible status is a claim of independent
            # validation. It is refused unless the claim carries linked,
            # verifiable evidence and a recorder identity (A6).
            if recorded_by is None:
                raise RegistryError(
                    f"status {status} requires recorded_by: who recorded this "
                    "validated run must be named so promotion can enforce "
                    "separation from the approver"
                )
            self._validate_validation_evidence(
                metrics_dict,
                experiment_id=experiment_id,
                own_run_id=run_id,
                recorded_by=recorded_by,
            )
        dataset_dict, dataset_fingerprint = _normalize_dataset(dataset)
        if status in PROMOTION_ELIGIBLE_STATUSES:
            reason = _provenance_decision(dataset_dict).reason
            if reason is not None:
                raise RegistryError(
                    f"status {status} cannot be recorded: {reason}; "
                    "synthetic, conflicting, malformed, and unknown "
                    "provenance is categorically ineligible for "
                    "promotion (APEX-002)"
                )
        code_version = str(code_version or detect_code_version())

        config_hash = _sha256(_canonical(config_dict))
        metrics_hash = _sha256(_canonical(metrics_dict))
        identity = {
            "experiment_id": experiment_id,
            "config_hash": config_hash,
            "dataset_fingerprint": dataset_fingerprint,
            "code_version": code_version,
            "seed": seed,
            "parent_run_id": parent_run_id,
        }
        identity_hash = _sha256(_canonical(identity))
        if run_id is None:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(attempt), 0) AS attempt FROM runs WHERE identity_hash = ?",
                (identity_hash,),
            ).fetchone()
            attempt = int(row["attempt"]) + 1
            run_id = _sha256(_canonical({**identity, "attempt": attempt}))
        else:
            run_id = str(run_id)
            existing = self._conn.execute(
                "SELECT run_id FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if existing is not None:
                raise RunAlreadyExists(f"run already exists: {run_id}")
            row = self._conn.execute(
                "SELECT COALESCE(MAX(attempt), 0) AS attempt FROM runs WHERE identity_hash = ?",
                (identity_hash,),
            ).fetchone()
            attempt = int(row["attempt"]) + 1

        try:
            self._insert_run(
                run_id=run_id,
                experiment_id=experiment_id,
                created_at=created_at,
                status=status,
                config_dict=config_dict,
                config_hash=config_hash,
                dataset_dict=dataset_dict,
                dataset_fingerprint=dataset_fingerprint,
                code_version=code_version,
                metrics_dict=metrics_dict,
                metrics_hash=metrics_hash,
                notes=notes,
                seed=seed,
                parent_run_id=parent_run_id,
                attempt=attempt,
                identity_hash=identity_hash,
                recorded_by=recorded_by,
            )
        except sqlite3.Error as exc:
            self._conn.rollback()
            raise RegistryError(f"run could not be recorded: {exc}") from exc
        return run_id

    def _insert_run(
        self,
        *,
        run_id: str,
        experiment_id: str,
        created_at: str | None,
        status: str,
        config_dict: dict[str, Any],
        config_hash: str,
        dataset_dict: dict[str, Any],
        dataset_fingerprint: str,
        code_version: str,
        metrics_dict: dict[str, Any],
        metrics_hash: str,
        notes: str,
        seed: int | None,
        parent_run_id: str | None,
        attempt: int,
        identity_hash: str,
        recorded_by: str | None,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO runs(
                run_id, experiment_id, created_at, status, config_json,
                config_hash, dataset_json, dataset_fingerprint, code_version,
                metrics_json, metrics_hash, notes, seed, parent_run_id,
                attempt, identity_hash, recorded_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                experiment_id,
                created_at or utcnow(),
                status,
                _canonical(config_dict),
                config_hash,
                _canonical(dataset_dict),
                dataset_fingerprint,
                code_version,
                _canonical(metrics_dict),
                metrics_hash,
                str(notes),
                seed,
                parent_run_id,
                attempt,
                identity_hash,
                recorded_by,
            ),
        )
        self._conn.execute(
            "INSERT INTO events(run_id, event, payload_json, created_at) "
            "VALUES (?, 'run_recorded', ?, ?)",
            (
                run_id,
                _canonical(
                    {"status": status, "attempt": attempt, "recorded_by": recorded_by}
                ),
                utcnow(),
            ),
        )
        self._conn.commit()

    def _validate_validation_evidence(
        self,
        metrics: Mapping[str, Any],
        *,
        experiment_id: str,
        own_run_id: str | None,
        recorded_by: str | None = None,
    ) -> dict[str, Any]:
        """Verify linked validation evidence or raise RegistryError.

        The evidence must be a mapping in metrics["validation"] with a
        passing status, a named validator, a timestamp, and evidence_ref
        pointing at an existing COMPLETED run in the same experiment.
        Absent or malformed evidence fails closed; it is never skipped.
        """
        validation = metrics.get("validation")
        if not isinstance(validation, Mapping):
            raise RegistryError(
                "promotion-eligible status requires metrics['validation'] to be "
                "a mapping with status, validator, evidence_ref, validated_at"
            )
        status = validation.get("status")
        if (
            not isinstance(status, str)
            or len(status) > 64
            or status.strip().upper() not in _VALIDATION_PASS_STATUSES
        ):
            raise RegistryError(
                f"validation status {status!r:.80} is not a passing result "
                f"(expected one of {sorted(_VALIDATION_PASS_STATUSES)})"
            )
        validator = validation.get("validator")
        if not isinstance(validator, str) or not validator.strip():
            raise RegistryError("validation evidence requires a named validator")
        if recorded_by is not None and _identity_key(validator) == _identity_key(recorded_by):
            raise RegistryError(
                "validator must differ from recorded_by: self-validation is "
                "not independent validation"
            )
        validated_at = validation.get("validated_at")
        if not isinstance(validated_at, str) or not validated_at.strip():
            raise RegistryError("validation evidence requires validated_at")
        try:
            parsed_at = datetime.fromisoformat(
                validated_at.strip().replace("Z", "+00:00")
            )
        except ValueError as exc:
            raise RegistryError(
                f"validated_at {validated_at!r} is not an ISO-8601 timestamp"
            ) from exc
        if parsed_at.tzinfo is None or parsed_at.utcoffset() is None:
            raise RegistryError("validated_at must include a timezone (use Z or +00:00)")
        evidence_ref = validation.get("evidence_ref")
        if not isinstance(evidence_ref, str) or not evidence_ref.strip():
            raise RegistryError(
                "validation evidence requires evidence_ref: the run_id of the "
                "COMPLETED run that constitutes the validation evidence"
            )
        evidence_ref = evidence_ref.strip()
        if own_run_id is not None and evidence_ref == str(own_run_id).strip():
            raise RegistryError("validation evidence cannot reference the run itself")
        row = self._conn.execute(
            "SELECT experiment_id, status, metrics_hash, dataset_json "
            "FROM runs WHERE run_id = ?",
            (evidence_ref,),
        ).fetchone()
        if row is None:
            raise RegistryError(
                f"validation evidence_ref {evidence_ref!r} does not exist in this registry"
            )
        if str(row["experiment_id"]) != experiment_id:
            raise RegistryError(
                "validation evidence_ref belongs to a different experiment; "
                "evidence must validate this experiment's run"
            )
        if str(row["status"]) != "COMPLETED":
            raise RegistryError(
                f"validation evidence run status is {row['status']!r}, not COMPLETED"
            )
        try:
            evidence_dataset = _loads_stored_json(
                row["dataset_json"], "dataset_json"
            )
        except RegistryError:
            evidence_dataset = None
        reason = _provenance_decision(evidence_dataset).reason
        if reason is not None:
            raise RegistryError(
                f"validation evidence run is ineligible: {reason}; "
                "synthetic, conflicting, malformed, and unknown "
                "provenance cannot validate a promotion-eligible "
                "run (APEX-002)"
            )
        pinned = validation.get("evidence_metrics_hash")
        if pinned is not None and str(pinned) != str(row["metrics_hash"]):
            raise RegistryError(
                "validation evidence_metrics_hash does not match the evidence run"
            )
        return dict(validation)

    def get_run(self, run_id: str) -> RunRecord:
        if not isinstance(run_id, str) or not run_id.strip():
            raise RegistryError("run_id must be a non-empty string")
        row = self._conn.execute(
            "SELECT * FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if row is None:
            raise RunNotFound(f"unknown run: {run_id}")
        experiment = self._conn.execute(
            "SELECT name FROM experiments WHERE id = ?", (row["experiment_id"],)
        ).fetchone()
        return RunRecord(
            run_id=row["run_id"],
            experiment_id=row["experiment_id"],
            experiment_name=str(experiment["name"]) if experiment else "",
            created_at=row["created_at"],
            status=row["status"],
            config=_loads_stored_json(row["config_json"], "config_json"),
            config_hash=row["config_hash"],
            dataset=_loads_stored_json(row["dataset_json"], "dataset_json"),
            dataset_fingerprint=row["dataset_fingerprint"],
            code_version=row["code_version"],
            metrics=_loads_stored_json(row["metrics_json"], "metrics_json"),
            metrics_hash=row["metrics_hash"],
            notes=row["notes"],
            seed=row["seed"],
            parent_run_id=row["parent_run_id"],
            attempt=int(row["attempt"]),
            identity_hash=row["identity_hash"],
            recorded_by=row["recorded_by"] if "recorded_by" in row.keys() else None,
        )

    def list_runs(
        self,
        experiment_id: str | None = None,
        *,
        experiment_name: str | None = None,
        status: str | None = None,
        limit: int | None = None,
    ) -> list[RunRecord]:
        for name, value in (
            ("experiment_id", experiment_id),
            ("experiment_name", experiment_name),
            ("status", status),
        ):
            if value is not None and not isinstance(value, str):
                raise RegistryError(f"{name} must be a string when provided")
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int)):
            raise RegistryError("limit must be an integer when provided")
        clauses: list[str] = []
        params: list[Any] = []
        if experiment_id is not None:
            clauses.append("r.experiment_id = ?")
            params.append(experiment_id)
        if experiment_name is not None:
            clauses.append("e.name = ?")
            params.append(experiment_name)
        if status is not None:
            clauses.append("r.status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order = "ORDER BY r.created_at, r.attempt"
        if limit is not None:
            order += " LIMIT ?"
            params.append(int(limit))
        rows = self._conn.execute(
            f"SELECT r.* FROM runs r JOIN experiments e ON e.id = r.experiment_id {where} {order}",
            params,
        ).fetchall()
        return [self._row_to_run(row) for row in rows]

    def _row_to_run(self, row: sqlite3.Row) -> RunRecord:
        experiment = self._conn.execute(
            "SELECT name FROM experiments WHERE id = ?", (row["experiment_id"],)
        ).fetchone()
        return RunRecord(
            run_id=row["run_id"],
            experiment_id=row["experiment_id"],
            experiment_name=str(experiment["name"]) if experiment else "",
            created_at=row["created_at"],
            status=row["status"],
            config=_loads_stored_json(row["config_json"], "config_json"),
            config_hash=row["config_hash"],
            dataset=_loads_stored_json(row["dataset_json"], "dataset_json"),
            dataset_fingerprint=row["dataset_fingerprint"],
            code_version=row["code_version"],
            metrics=_loads_stored_json(row["metrics_json"], "metrics_json"),
            metrics_hash=row["metrics_hash"],
            notes=row["notes"],
            seed=row["seed"],
            parent_run_id=row["parent_run_id"],
            attempt=int(row["attempt"]),
            identity_hash=row["identity_hash"],
            recorded_by=row["recorded_by"] if "recorded_by" in row.keys() else None,
        )

    # ------------------------------------------------------------------
    # Comparison and promotion
    # ------------------------------------------------------------------
    def compare(self, run_ids: Sequence[str]) -> list[dict[str, Any]]:
        if not run_ids:
            return []
        runs = [self.get_run(run_id) for run_id in run_ids]
        runs.sort(key=lambda run: run.created_at)
        return [run.to_dict() for run in runs]

    def best_run(
        self,
        experiment_id: str,
        *,
        metric: str = "sharpe",
        maximize: bool = True,
        status: str | None = "VALIDATED",
    ) -> RunRecord | None:
        runs = self.list_runs(experiment_id, status=status)

        def _normalized(run: RunRecord) -> str:
            # Pre-A6 registries stored status strings verbatim, so legacy
            # rows may carry lowercase/whitespace variants. Pool decisions
            # must hold against realistic legacy data, not only canonical
            # statuses.
            status_text = str(run.status)
            return status_text.strip().upper() if len(status_text) <= 64 else ""

        if status is None:
            # "Best" must never be a failed or rejected attempt (coverage
            # tombstones are recorded REJECTED, T7). They enter the pool
            # only when that status is explicitly requested.
            runs = [
                run for run in runs if _normalized(run) not in {"REJECTED", "FAILED"}
            ]
        # Legacy registries can contain self-declared VALIDATED rows from
        # before evidence linkage was enforced. In any selection pool that
        # includes promotion-eligible statuses (the default, or status=None
        # for all), such rows count only if their evidence verifies and
        # their recorder is named, exactly as at promotion time.
        verified = []
        for run in runs:
            if _normalized(run) not in PROMOTION_ELIGIBLE_STATUSES:
                verified.append(run)
                continue
            if not run.recorded_by or not run.recorded_by.strip():
                continue
            if not _provenance_decision(run.dataset).eligible:
                continue
            try:
                self._validate_validation_evidence(
                    run.metrics,
                    experiment_id=run.experiment_id,
                    own_run_id=run.run_id,
                    recorded_by=run.recorded_by,
                )
            except RegistryError:
                continue
            verified.append(run)
        runs = verified
        if not runs:
            return None

        def value(run: RunRecord) -> float:
            try:
                return float(run.metrics.get(metric, run.metrics.get(metric.split(".")[0], 0.0)))
            except (TypeError, ValueError):
                return float("-inf") if maximize else float("inf")

        return max(runs, key=value) if maximize else min(runs, key=value)

    def promote(
        self,
        run_id: str,
        *,
        approved_by: str,
        approval_ref: str,
        reason: str = "",
    ) -> Promotion:
        """Promote a validated run. There is no validation bypass.

        Enforcement: the run must carry a promotion-eligible status, its
        linked validation evidence is re-verified against current registry
        state, and the approver must differ from whoever recorded the run.
        Attestation: approved_by/approval_ref are recorded claims, not
        authenticated identity (see module docstring).
        """
        if not isinstance(run_id, str) or not run_id.strip():
            raise InvalidPromotion("run_id must be a non-empty string")
        if not isinstance(approved_by, str) or not approved_by.strip():
            raise InvalidPromotion("approved_by is required")
        if not isinstance(approval_ref, str) or not approval_ref.strip():
            raise InvalidPromotion("approval_ref is required")
        run = self.get_run(run_id)
        reason = _provenance_decision(run.dataset).reason
        if reason is not None:
            raise InvalidPromotion(
                f"run provenance is ineligible: {reason}; synthetic, "
                "conflicting, malformed, and unknown provenance is "
                "categorically ineligible for promotion (APEX-002); "
                "the historical record is preserved unmodified"
            )
        if run.status not in PROMOTION_ELIGIBLE_STATUSES:
            raise InvalidPromotion(
                f"run status {run.status!r} is not promotion-eligible; record the run "
                "as VALIDATED only after independent validation with linked evidence"
            )
        try:
            validation = self._validate_validation_evidence(
                run.metrics,
                experiment_id=run.experiment_id,
                own_run_id=run.run_id,
                recorded_by=run.recorded_by,
            )
        except RegistryError as exc:
            raise InvalidPromotion(
                f"run validation evidence does not verify: {exc}"
            ) from exc
        if _identity_key(str(validation.get("validator", ""))) == _identity_key(approved_by):
            raise InvalidPromotion(
                "validator must differ from approved_by: the approver cannot "
                "also be the validator"
            )
        if not run.recorded_by or not run.recorded_by.strip():
            raise InvalidPromotion(
                "run has no recorded_by provenance; legacy or unattributed runs "
                "cannot be promoted — re-record with recorded_by and linked evidence"
            )
        if _identity_key(approved_by) == _identity_key(run.recorded_by):
            raise InvalidPromotion(
                "self-approval is not permitted: approved_by must differ from "
                f"recorded_by ({run.recorded_by!r})"
            )
        existing = self._conn.execute(
            "SELECT run_id FROM promotions WHERE run_id = ?", (run_id,)
        ).fetchone()
        if existing is not None:
            raise InvalidPromotion(f"run already promoted: {run_id}")
        promotion = Promotion(
            run_id=run_id,
            approved_by=str(approved_by).strip(),
            approval_ref=str(approval_ref).strip(),
            reason=str(reason),
            created_at=utcnow(),
        )
        try:
            self._conn.execute(
                "INSERT INTO promotions(run_id, approved_by, approval_ref, reason, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    promotion.run_id,
                    promotion.approved_by,
                    promotion.approval_ref,
                    promotion.reason,
                    promotion.created_at,
                ),
            )
            self._conn.execute(
                "INSERT INTO events(run_id, event, payload_json, created_at) "
                "VALUES (?, 'promoted', ?, ?)",
                (
                    run_id,
                    _canonical(promotion.__dict__),
                    promotion.created_at,
                ),
            )
            self._conn.commit()
        except sqlite3.Error as exc:
            self._conn.rollback()
            raise InvalidPromotion(f"promotion could not be recorded: {exc}") from exc
        return promotion

    def is_promoted(self, run_id: str) -> bool:
        if not isinstance(run_id, str) or not run_id.strip():
            raise RegistryError("run_id must be a non-empty string")
        return (
            self._conn.execute(
                "SELECT 1 FROM promotions WHERE run_id = ?", (run_id,)
            ).fetchone()
            is not None
        )

    def promotion(self, run_id: str) -> Promotion | None:
        if not isinstance(run_id, str) or not run_id.strip():
            raise RegistryError("run_id must be a non-empty string")
        row = self._conn.execute(
            "SELECT * FROM promotions WHERE run_id = ?", (run_id,)
        ).fetchone()
        if row is None:
            return None
        return Promotion(
            run_id=row["run_id"],
            approved_by=row["approved_by"],
            approval_ref=row["approval_ref"],
            reason=row["reason"],
            created_at=row["created_at"],
        )

    def audit(self, run_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM events WHERE run_id = ? ORDER BY event_id", (run_id,)
        ).fetchall()
        return [
            {
                "event_id": row["event_id"],
                "event": row["event"],
                "payload": _loads_stored_json(row["payload_json"], "payload_json"),
                "created_at": row["created_at"],
            }
            for row in rows
        ]