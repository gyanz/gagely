"""Resolve user-provided gage names to Contrail ``or_site_id`` values.

Supports a *validate-before-download* workflow: build the
``gage -> or_site_id`` mapping up front from
:func:`gageus.contrail.get_site_metadata`, raise on missing or ambiguous
entries, and only then issue Contrail data calls.
"""

import re
from difflib import SequenceMatcher
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

__all__ = [
    "resolve_gages",
    "validate_gages",
    "GageResolutionError",
]

_FILLER_TOKENS = frozenset(
    {"the", "at", "near", "of", "on", "station", "gage", "gauge"}
)


def _normalize(name: str) -> str:
    return re.sub(r"\s+", " ", name or "").strip().lower()


def _tokens(name: str) -> set:
    cleaned = re.sub(r"[^\w\s]", " ", (name or "").lower())
    return {t for t in cleaned.split() if t and t not in _FILLER_TOKENS}


def _collect_candidates(
    gage: str,
    site_meta: List[Mapping[str, Optional[str]]],
    fuzzy_threshold: float,
) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    """Run the cascade and return ``(method, candidates)``.

    Stops at the first tier that produces hits. Each candidate is a dict
    ``{"row": <site_meta row>, "ratio": float | None}``.
    """
    gage_norm = _normalize(gage)

    # Tier 1: exact normalized match (case-insensitive, whitespace-collapsed).
    exact = [
        {"row": row, "ratio": 1.0}
        for row in site_meta
        if _normalize(row.get("location") or "") == gage_norm and gage_norm
    ]
    if exact:
        return ("exact", exact)

    # Tier 2: token-set containment (filler words stripped; either side may
    # be the subset, so longer/shorter surface forms still match).
    gage_tokens = _tokens(gage)
    if gage_tokens:
        token_hits = []
        for row in site_meta:
            loc_tokens = _tokens(row.get("location") or "")
            if not loc_tokens:
                continue
            if gage_tokens <= loc_tokens or loc_tokens <= gage_tokens:
                token_hits.append({"row": row, "ratio": None})
        if token_hits:
            return ("tokens", token_hits)

    # Tier 3: fuzzy ratio via SequenceMatcher; collect every row at or above
    # the threshold and sort by ratio so the best candidate is first.
    fuzzy_hits = []
    for row in site_meta:
        loc_norm = _normalize(row.get("location") or "")
        if not loc_norm:
            continue
        ratio = SequenceMatcher(None, gage_norm, loc_norm).ratio()
        if ratio >= fuzzy_threshold:
            fuzzy_hits.append({"row": row, "ratio": ratio})
    if fuzzy_hits:
        fuzzy_hits.sort(key=lambda c: c["ratio"], reverse=True)
        return ("fuzzy", fuzzy_hits)

    return (None, [])


def resolve_gages(
    gages: Iterable[str],
    site_meta: List[Mapping[str, Optional[str]]],
    fuzzy_threshold: float = 0.85,
) -> Dict[str, Any]:
    """Resolve gage names to Contrail ``or_site_id`` via a 3-tier cascade.

    For each gage in ``gages``, the cascade is run against ``site_meta``:

    1. **Exact normalized** - case-insensitive, whitespace-collapsed match
       against the ``"location"`` field.
    2. **Token-set containment** - punctuation stripped, lower-cased, with
       common filler words (``the``, ``at``, ``near``, ``of``, ``on``,
       ``station``, ``gage``, ``gauge``) removed; either token set must be
       a subset of the other.
    3. **Fuzzy ratio** - :class:`difflib.SequenceMatcher` ratio at least
       ``fuzzy_threshold``.

    The cascade stops at the first tier that produces hits. At that tier,
    **all** matching rows are collected:

    - 1 candidate  -> resolved (gage maps to that row's ``or_site_id``).
    - 2+ candidates -> ambiguous (caller must rename the gage to
      disambiguate). Multiple matches are possible at tiers 2 and 3 even
      though ``site_meta`` itself has one entry per site.
    - 0 candidates at every tier -> missing.

    Parameters
    ----------
    gages : iterable of str
        Gage names to resolve.
    site_meta : list of dict
        Output of :func:`gageus.contrail.get_site_metadata`. Each dict
        must contain ``"location"`` and ``"or_site_id"`` keys.
    fuzzy_threshold : float, default 0.85
        Minimum ``SequenceMatcher`` ratio (0.0-1.0) for tier 3.

    Returns
    -------
    dict
        Has the keys:

        ``"resolved"`` : ``dict[str, str]``
            Mapping of gage name -> ``or_site_id`` for unambiguous matches.
        ``"missing"`` : ``list[str]``
            Gage names with no candidate at any tier (input order
            preserved).
        ``"ambiguous"`` : ``list[dict]``
            One entry per gage that produced multiple candidates at its
            first non-empty tier. Each entry has keys:

            * ``"gage"`` - the input gage name.
            * ``"method"`` - ``"exact"``, ``"tokens"``, or ``"fuzzy"``.
            * ``"candidates"`` - list of dicts with keys ``"location"``,
              ``"or_site_id"``, and ``"ratio"`` (the SequenceMatcher score
              for fuzzy hits, or ``None`` for token / exact hits).
    """
    resolved: Dict[str, Any] = {}
    missing: List[str] = []
    ambiguous: List[Dict[str, Any]] = []

    for gage in gages:
        method, candidates = _collect_candidates(gage, site_meta, fuzzy_threshold)
        if method is None:
            missing.append(gage)
            continue
        if len(candidates) == 1:
            resolved[gage] = candidates[0]["row"].get("or_site_id")
            continue
        ambiguous.append(
            {
                "gage": gage,
                "method": method,
                "candidates": [
                    {
                        "location": c["row"].get("location"),
                        "or_site_id": c["row"].get("or_site_id"),
                        "ratio": c["ratio"],
                    }
                    for c in candidates
                ],
            }
        )

    return {"resolved": resolved, "missing": missing, "ambiguous": ambiguous}


class GageResolutionError(ValueError):
    """Raised by :func:`validate_gages` for missing or ambiguous gages.

    Carries the full :func:`resolve_gages` outcome on the exception so
    callers can inspect it programmatically:

    Attributes
    ----------
    missing : list[str]
        Gages with no match.
    ambiguous : list[dict]
        Gages with multiple candidates; same shape as the
        ``"ambiguous"`` entries returned by :func:`resolve_gages`.
    resolved : dict[str, str]
        The gage -> ``or_site_id`` mapping built for the gages that *did*
        resolve cleanly. Provided so callers can still use the partial
        result if appropriate.
    """

    def __init__(self, missing, ambiguous, resolved=None):
        self.missing = list(missing)
        self.ambiguous = list(ambiguous)
        self.resolved = dict(resolved or {})
        super().__init__(self._format_message())

    def _format_message(self) -> str:
        lines = [
            "Cannot resolve %d gage(s) before download:"
            % (len(self.missing) + len(self.ambiguous))
        ]
        if self.missing:
            lines.append("")
            lines.append("Missing (no match in site_meta):")
            for gage in self.missing:
                lines.append("  - %r" % gage)
        if self.ambiguous:
            lines.append("")
            lines.append(
                "Ambiguous (multiple candidates - rename the gage to disambiguate):"
            )
            for item in self.ambiguous:
                lines.append("  - %r  [%s]" % (item["gage"], item["method"]))
                for cand in item["candidates"]:
                    if cand["ratio"] is None:
                        lines.append(
                            "      -> %r  (or_site_id=%s)"
                            % (cand["location"], cand["or_site_id"])
                        )
                    else:
                        lines.append(
                            "      -> %r  (or_site_id=%s, ratio=%.3f)"
                            % (cand["location"], cand["or_site_id"], cand["ratio"])
                        )
        return "\n".join(lines)


def validate_gages(
    gages: Iterable[str],
    site_meta: List[Mapping[str, Optional[str]]],
    fuzzy_threshold: float = 0.85,
) -> Dict[str, Any]:
    """Pre-flight check that resolves gages or raises.

    Thin wrapper around :func:`resolve_gages` intended to run before any
    Contrail data download so the pipeline fails fast with actionable
    errors instead of issuing partial / mismatched fetches.

    Parameters
    ----------
    Same as :func:`resolve_gages`.

    Returns
    -------
    dict[str, str]
        Mapping of every input gage name to its ``or_site_id``.

    Raises
    ------
    GageResolutionError
        If any gage has no match (``missing``) or matches more than one
        location at its first non-empty tier (``ambiguous``). The
        exception carries the structured outcome on its attributes.
    """
    outcome = resolve_gages(gages, site_meta, fuzzy_threshold=fuzzy_threshold)
    if outcome["missing"] or outcome["ambiguous"]:
        raise GageResolutionError(
            outcome["missing"],
            outcome["ambiguous"],
            outcome["resolved"],
        )
    return outcome["resolved"]
