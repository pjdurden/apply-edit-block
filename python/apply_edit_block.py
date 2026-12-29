"""
apply-edit-block
A standalone strategy ladder for applying "search/replace" edit blocks
(the kind coding agents emit) to source text, with graceful fallbacks
when the search text is not byte-exact.

This is a Python port of the JavaScript package `apply-edit-block`. See
the JavaScript source (index.js) at the repository root for the
original implementation; this module matches its behavior exactly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, NamedTuple, Optional, Union

__all__ = [
    "Edit",
    "EditResult",
    "MultiResult",
    "apply_edit",
    "apply_edits",
    "parse_blocks",
    "similarity",
    "DEFAULT_ANCHOR_SLACK",
    "DEFAULT_THRESHOLD",
]

# Internal defaults. Plain data, edit freely if you fork this file.
DEFAULT_ANCHOR_SLACK = 2
DEFAULT_THRESHOLD = 0.85


@dataclass(frozen=True)
class Edit:
    """A single search/replace edit block."""

    search: str
    replace: str


@dataclass(frozen=True)
class EditResult:
    """The result of applying a single edit block."""

    ok: bool
    text: str
    strategy: Optional[str]
    similarity: float
    start: int
    end: int


@dataclass(frozen=True)
class MultiResult:
    """The result of applying a sequence of edit blocks."""

    ok: bool
    text: str
    results: List[EditResult] = field(default_factory=list)
    applied: int = 0


EditLike = Union[Edit, Dict[str, Any]]


class _Line(NamedTuple):
    """A source line with its char offsets: source[start:end] == text."""

    text: str
    start: int
    end: int


_TRAILING_WS_RE = re.compile(r"[ \t]+$")
_LEADING_WS_RE = re.compile(r"^[ \t]+")
_LEADING_WS_MATCH_RE = re.compile(r"^[ \t]*")


def _strip_trailing(line: str) -> str:
    """Strip trailing spaces/tabs from a line."""
    return _TRAILING_WS_RE.sub("", line)


def _strip_leading(line: str) -> str:
    """Strip leading spaces/tabs from a line."""
    return _LEADING_WS_RE.sub("", line)


def _leading_ws(line: str) -> str:
    """Return the leading whitespace substring of a line."""
    m = _LEADING_WS_MATCH_RE.match(line)
    return m.group(0) if m else ""


def _get_lines(source: str) -> List[_Line]:
    """Split source into line records with char offsets, so a matched
    line range maps to [start, end)."""
    lines: List[_Line] = []
    offset = 0
    for text in source.split("\n"):
        end = offset + len(text)
        lines.append(_Line(text=text, start=offset, end=end))
        offset = end + 1  # account for the '\n' removed by split
    return lines


def _build_result(
    source: str,
    replace_text: str,
    strategy: str,
    start: int,
    end: int,
    sim: float,
) -> EditResult:
    """Build a successful EditResult by splicing replace_text into
    source at [start, end)."""
    text = source[:start] + replace_text + source[end:]
    return EditResult(ok=True, text=text, strategy=strategy, similarity=sim, start=start, end=end)


class _SlideHit(NamedTuple):
    index: int
    start: int
    end: int


def _slide_match(
    source_lines: List[_Line], search_lines: List[str], normalize
) -> Optional[_SlideHit]:
    """Slide a window matching search_lines against source_lines
    line-by-line under a comparator."""
    n = len(search_lines)
    if len(source_lines) < n:
        return None
    normalized_search = [normalize(l) for l in search_lines]
    for i in range(0, len(source_lines) - n + 1):
        matched = True
        for j in range(n):
            if normalize(source_lines[i + j].text) != normalized_search[j]:
                matched = False
                break
        if matched:
            return _SlideHit(index=i, start=source_lines[i].start, end=source_lines[i + n - 1].end)
    return None


class _IndentHit(NamedTuple):
    start: int
    end: int
    delta: int


def _try_indent(source_lines: List[_Line], search_lines: List[str]) -> Optional[_IndentHit]:
    """Strategy 3: 'indent' - compare with leading whitespace stripped,
    then compute the shift."""
    hit = _slide_match(source_lines, search_lines, _strip_leading)
    if hit is None:
        return None
    source_indent = len(_leading_ws(source_lines[hit.index].text))
    search_indent = len(_leading_ws(search_lines[0]))
    return _IndentHit(start=hit.start, end=hit.end, delta=source_indent - search_indent)


def _apply_indent_delta(replace: str, delta: int) -> str:
    """Apply a uniform indent shift to every non-blank line of the
    replacement."""
    if delta == 0:
        return replace

    def shift_line(line: str) -> str:
        if line.strip() == "":
            return line
        if delta > 0:
            return " " * delta + line
        return line[min(-delta, len(_leading_ws(line))):]

    return "\n".join(shift_line(l) for l in replace.split("\n"))


class _AnchorHit(NamedTuple):
    start: int
    end: int


def _try_anchor(
    source_lines: List[_Line], search_lines: List[str], anchor_slack: int
) -> Optional[_AnchorHit]:
    """Strategy 4: 'anchor' - match on the first/last non-empty search
    lines with slack on the gap."""
    non_empty_idxs = [i for i, l in enumerate(search_lines) if l.strip() != ""]
    if not non_empty_idxs:
        return None
    first_idx = non_empty_idxs[0]
    last_idx = non_empty_idxs[-1]
    first_line = search_lines[first_idx].strip()
    last_line = search_lines[last_idx].strip()
    expected_gap = last_idx - first_idx
    for i in range(len(source_lines)):
        if source_lines[i].text.strip() != first_line:
            continue
        for j in range(i, len(source_lines)):
            if source_lines[j].text.strip() != last_line:
                continue
            if abs(j - i - expected_gap) <= anchor_slack:
                return _AnchorHit(start=source_lines[i].start, end=source_lines[j].end)
    return None


def _lcs_length(a: List[str], b: List[str]) -> int:
    """Longest common subsequence length between two arrays, by
    element equality."""
    n = len(a)
    m = len(b)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            if a[i - 1] == b[j - 1]:
                dp[i][j] = dp[i - 1][j - 1] + 1
            else:
                dp[i][j] = max(dp[i - 1][j], dp[i][j - 1])
    return dp[n][m]


def similarity(a: str, b: str) -> float:
    """Normalized line-level similarity between two strings, 0..1.

    Computed as the longest-common-subsequence over the two line
    arrays, divided by the longer array's length. Used by the 'fuzzy'
    strategy.
    """
    lines_a = a.split("\n")
    lines_b = b.split("\n")
    max_len = max(len(lines_a), len(lines_b))
    return _lcs_length(lines_a, lines_b) / max_len


class _FuzzyResult(NamedTuple):
    match: Optional[_AnchorHit]
    best_score: float


def _try_fuzzy(source_lines: List[_Line], search_lines: List[str], threshold: float) -> _FuzzyResult:
    """Strategy 5: 'fuzzy' - slide a window and score it against the
    search text."""
    search_text = "\n".join(search_lines)
    win_size = len(search_lines)
    if len(source_lines) < win_size:
        whole = "\n".join(l.text for l in source_lines)
        return _FuzzyResult(match=None, best_score=similarity(search_text, whole))
    best_score = -1.0
    best_index = -1
    for i in range(0, len(source_lines) - win_size + 1):
        window_text = "\n".join(l.text for l in source_lines[i : i + win_size])
        score = similarity(search_text, window_text)
        if score > best_score:
            best_score = score
            best_index = i
    if best_score >= threshold:
        match = _AnchorHit(start=source_lines[best_index].start, end=source_lines[best_index + win_size - 1].end)
        return _FuzzyResult(match=match, best_score=best_score)
    return _FuzzyResult(match=None, best_score=best_score)


def _field(edit: EditLike, name: str) -> Any:
    """Read `name` off an Edit dataclass or a dict, mirroring JS's
    permissive property access on edit.search / edit.replace."""
    if isinstance(edit, dict):
        return edit.get(name)
    return getattr(edit, name, None)


def apply_edit(
    source: str,
    edit: EditLike,
    *,
    anchor_slack: int = DEFAULT_ANCHOR_SLACK,
    threshold: float = DEFAULT_THRESHOLD,
) -> EditResult:
    """Apply one search/replace edit block to source text, trying a
    ladder of matching strategies from strict to fuzzy and stopping at
    the first success.

    `edit` may be an `Edit` dataclass or a dict with `search`/`replace`
    keys.

    Raises `TypeError` if `source` or the search text is not a string.
    A failed match never raises; it returns `ok=False` with the
    original `source` in `text`.
    """
    if not isinstance(source, str):
        raise TypeError("source must be a string")
    search = _field(edit, "search") if edit is not None else None
    if edit is None or not isinstance(search, str):
        raise TypeError("edit.search must be a string")

    replace_raw = _field(edit, "replace")
    replace = replace_raw if isinstance(replace_raw, str) else ""

    if search == "":
        return EditResult(ok=True, text=replace + source, strategy="empty-search", similarity=1, start=0, end=0)

    # 1. exact
    exact_idx = source.find(search)
    if exact_idx != -1:
        return _build_result(source, replace, "exact", exact_idx, exact_idx + len(search), 1)

    source_lines = _get_lines(source)
    search_lines = search.split("\n")

    # 2. trailing-ws
    tw = _slide_match(source_lines, search_lines, _strip_trailing)
    if tw is not None:
        sim = similarity(search, source[tw.start : tw.end])
        return _build_result(source, replace, "trailing-ws", tw.start, tw.end, sim)

    # 3. indent
    ind = _try_indent(source_lines, search_lines)
    if ind is not None:
        sim = similarity(search, source[ind.start : ind.end])
        adjusted = _apply_indent_delta(replace, ind.delta)
        return _build_result(source, adjusted, "indent", ind.start, ind.end, sim)

    # 4. anchor
    anc = _try_anchor(source_lines, search_lines, anchor_slack)
    if anc is not None:
        sim = similarity(search, source[anc.start : anc.end])
        return _build_result(source, replace, "anchor", anc.start, anc.end, sim)

    # 5. fuzzy
    fz = _try_fuzzy(source_lines, search_lines, threshold)
    if fz.match is not None:
        sim = similarity(search, source[fz.match.start : fz.match.end])
        return _build_result(source, replace, "fuzzy", fz.match.start, fz.match.end, sim)

    return EditResult(ok=False, text=source, strategy=None, similarity=max(fz.best_score, 0), start=-1, end=-1)


def apply_edits(
    source: str,
    edits: List[EditLike],
    *,
    anchor_slack: int = DEFAULT_ANCHOR_SLACK,
    threshold: float = DEFAULT_THRESHOLD,
) -> MultiResult:
    """Apply a list of edits in order, each to the output of the
    previous one. Stops at the first failure."""
    text = source
    results: List[EditResult] = []
    applied = 0
    for edit in edits:
        result = apply_edit(text, edit, anchor_slack=anchor_slack, threshold=threshold)
        results.append(result)
        if not result.ok:
            return MultiResult(ok=False, text=text, results=results, applied=applied)
        text = result.text
        applied += 1
    return MultiResult(ok=True, text=text, results=results, applied=applied)


_START_RE = re.compile(r"^(<{3,})(?:\s+(SEARCH)(?=\s|$))?")
_DIVIDER_RE = re.compile(r"^={3,}")
_END_RE = re.compile(r"^(>{3,})(?:\s+(REPLACE)(?=\s|$))?")


def parse_blocks(text: str) -> List[Edit]:
    """Parse the conventional fenced search/replace block format:

    ```
    <<<<<<< SEARCH
    old code
    =======
    new code
    >>>>>>> REPLACE
    ```

    The divider and end must match the opening width (3+ characters).
    A SEARCH opener requires a REPLACE closer. Unclosed blocks are skipped.

    Returns a list of `Edit` dataclass instances (not dicts).
    """
    lines = text.split("\n")
    blocks: List[Edit] = []
    state = "none"  # 'none' | 'search' | 'replace'
    width = 0
    labelled = False
    search_lines: List[str] = []
    replace_lines: List[str] = []
    for line in lines:
        start = _START_RE.match(line)
        if start:
            width = len(start[1])
            labelled = bool(start[2])
            state = "search"
            search_lines = []
            replace_lines = []
            continue
        if state == "search":
            divider = _DIVIDER_RE.match(line)
            if divider and len(divider[0]) == width:
                state = "replace"
            else:
                search_lines.append(line)
            continue
        if state == "replace":
            end = _END_RE.match(line)
            if end and len(end[1]) == width and (not labelled or end[2]):
                blocks.append(Edit(search="\n".join(search_lines), replace="\n".join(replace_lines)))
                state = "none"
            else:
                replace_lines.append(line)

    return blocks
