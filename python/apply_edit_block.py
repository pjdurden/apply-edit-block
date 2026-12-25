"""
apply-edit-block
A standalone strategy ladder for applying "search/replace" edit blocks
(the kind coding agents emit) to source text, with graceful fallbacks
when the search text is not byte-exact.

This is a Python port of the JavaScript package `apply-edit-block`. See
the JavaScript source (index.js) at the repository root for the
original implementation; this module matches its behavior.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, NamedTuple, Optional, Tuple, Union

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


# What JavaScript's String.prototype.trim() removes, so that both
# implementations agree on which lines are blank.
_WS = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"


def _get_lines(source: str) -> List[_Line]:
    """Split source into line records with char offsets, so a matched
    line range maps to [start, end). A CR before the LF counts as part of
    the line ending, and a leading byte order mark as part of the file, so
    neither takes part in matching or gets replaced."""
    lines: List[_Line] = []
    offset = 1 if source.startswith("\ufeff") else 0
    for raw in source[offset:].split("\n"):
        text = raw[:-1] if raw.endswith("\r") else raw
        lines.append(_Line(text=text, start=offset, end=offset + len(text)))
        offset += len(raw) + 1  # account for the '\n' removed by split
    return lines


def _to_lf(text: str) -> str:
    """Normalize CRLF line endings, and a CR left at the very end, to plain LF."""
    text = text.replace("\r\n", "\n")
    return text[:-1] if text.endswith("\r") else text


def _with_eol(text: str, eol: str) -> str:
    """Rewrite the line endings of an LF-only text."""
    return text.replace("\n", "\r\n") if eol == "\r\n" else text


def _eol_at(source: str, offset: int) -> str:
    """The line ending source uses at the given offset (or just before it,
    on the last line)."""
    i = source.find("\n", offset)
    if i == -1:
        i = source.rfind("\n")
    return "\r\n" if i > 0 and source[i - 1] == "\r" else "\n"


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


class _Search(NamedTuple):
    lines: List[str]
    ends_nl: bool


def _replace_lines(
    source: str,
    source_lines: List[_Line],
    search: _Search,
    first: int,
    last: int,
    replace_text: str,
    strategy: str,
) -> EditResult:
    """Build the EditResult for the line-based strategies, which replace
    the source lines first..last. The line ending after the last one is left
    alone, unless the search ended with a newline and the edit deletes the
    lines altogether."""
    start = source_lines[first].start
    end = source_lines[last].end
    text = replace_text
    if search.ends_nl:
        if text == "" and last + 1 < len(source_lines):
            end = source_lines[last + 1].start
        if text.endswith("\n"):
            text = text[:-1]
    matched = [l.text for l in source_lines[first : last + 1]]
    sim = _line_similarity(search.lines, matched)
    return _build_result(source, _with_eol(text, _eol_at(source, start)), strategy, start, end, sim)


def _slide_match(source_lines: List[_Line], search_lines: List[str], normalize) -> int:
    """Index of the first source line where search_lines match line-by-line
    under a comparator, or -1."""
    n = len(search_lines)
    normalized_source = [normalize(l.text) for l in source_lines]
    normalized_search = [normalize(l) for l in search_lines]
    for i in range(0, len(source_lines) - n + 1):
        if normalized_source[i : i + n] == normalized_search:
            return i
    return -1


def _reindent(replace: str, pairs: List[Tuple[str, str]]) -> str:
    """Re-indent the replacement the way the source is indented. `pairs`
    holds (search line, source line) for lines known to correspond. A
    replacement line whose indentation occurs in the search gets the
    source's indentation for it; any other line is shifted by the same
    amount as the first pair."""
    indents = [(_leading_ws(a), _leading_ws(b)) for a, b in pairs if a.strip(_WS) != ""]
    if all(a == b for a, b in indents):
        return replace

    known: Dict[str, Optional[str]] = {}
    for a, b in indents:
        # Indentation that maps to two different ones tells us nothing.
        known[a] = None if a in known and known[a] != b else b
    from_, to = indents[0]
    delta = len(to) - len(from_)
    spaces_per_tab = _detect_spaces_per_tab(indents)

    def shift_line(line: str) -> str:
        if line.strip(_WS) == "":
            return line
        ws = _leading_ws(line)
        body = line[len(ws) :]
        mapped = known.get(ws)
        if mapped is not None:
            return mapped + body
        if spaces_per_tab > 0 and ws.strip(" ") == "":
            tabs = len(to) + int((len(ws) - len(from_)) / spaces_per_tab)
            return "\t" * max(tabs, 0) + body
        if ws.startswith(from_):
            return to + ws[len(from_) :] + body
        if delta > 0:
            return to[:delta] + line
        return line[min(-delta, len(ws)) :]

    return "\n".join(shift_line(l) for l in replace.split("\n"))


def _detect_spaces_per_tab(indents: List[Tuple[str, str]]) -> int:
    """How many search spaces stand for one source tab, or 0 if that is not
    what differs."""
    if any(a.strip(" ") != "" or b.strip("\t") != "" for a, b in indents):
        return 0
    from_, to = indents[0]
    other = next(((a, b) for a, b in indents if a != from_ and b != to), None)
    spaces = len(other[0]) - len(from_) if other else len(from_)
    tabs = len(other[1]) - len(to) if other else len(to)
    if tabs == 0 or spaces % tabs != 0:
        return 0
    return max(spaces // tabs, 0)


class _AnchorHit(NamedTuple):
    first: int
    last: int
    score: float
    off: int
    first_idx: int
    last_idx: int


def _try_anchor(
    source_lines: List[_Line], search_lines: List[str], anchor_slack: float
) -> Optional[_AnchorHit]:
    """Strategy 4: 'anchor' - match on the first/last non-empty search
    lines with slack on the gap. Of several candidates, the one whose
    interior resembles the search most wins, then the one closest to the
    expected size, then the first."""
    trimmed_search = [l.strip(_WS) for l in search_lines]
    non_empty_idxs = [i for i, l in enumerate(trimmed_search) if l != ""]
    if not non_empty_idxs:
        return None
    first_idx = non_empty_idxs[0]
    last_idx = non_empty_idxs[-1]
    wanted = trimmed_search[first_idx : last_idx + 1]
    trimmed_source = [l.text.strip(_WS) for l in source_lines]
    gap = last_idx - first_idx

    best: Optional[_AnchorHit] = None
    for i in range(len(trimmed_source)):
        if trimmed_source[i] != wanted[0]:
            continue
        for j in range(i, len(trimmed_source)):
            if j > i + gap + anchor_slack:
                break
            off = abs(j - i - gap)
            if off > anchor_slack or trimmed_source[j] != wanted[gap]:
                continue
            score = _line_similarity(wanted, trimmed_source[i : j + 1])
            if best is None or score > best.score or (score == best.score and off < best.off):
                best = _AnchorHit(i, j, score, off, first_idx, last_idx)
    return best


def _drop_outer_blank_lines(replace: str, leading: int, trailing: int) -> str:
    """The anchor strategy matches from the first to the last non-empty
    search line, so blank lines around those are not part of what gets
    replaced. Drop as many from the replacement, or they would be added a
    second time."""
    lines = replace.split("\n")
    while leading > 0 and len(lines) > 1 and lines[0].strip(_WS) == "":
        lines.pop(0)
        leading -= 1
    while trailing > 0 and len(lines) > 1 and lines[-1].strip(_WS) == "":
        lines.pop()
        trailing -= 1
    return "\n".join(lines)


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
    return _line_similarity(a.split("\n"), b.split("\n"))


def _line_similarity(lines_a: List[str], lines_b: List[str]) -> float:
    """similarity() for texts that are already split into lines."""
    return _lcs_length(lines_a, lines_b) / max(len(lines_a), len(lines_b))


def _line_distance(a: List[str], b: List[str]) -> int:
    """Line-level edit distance: how many lines were changed, added or removed."""
    prev = list(range(len(b) + 1))
    for i, line in enumerate(a, 1):
        row = [i]
        for j in range(1, len(b) + 1):
            change = prev[j - 1] + (0 if line == b[j - 1] else 1)
            row.append(min(change, prev[j] + 1, row[j - 1] + 1))
        prev = row
    return prev[-1]


class _FuzzyResult(NamedTuple):
    match: Optional[Tuple[int, int]]
    score: float


def _try_fuzzy(
    source_lines: List[_Line], search_lines: List[str], threshold: float, slack: float
) -> _FuzzyResult:
    """Strategy 5: 'fuzzy' - slide a window the size of the search text
    over the source and score it. If the best window passes, its edges then
    move by up to `slack` lines to where the fewest lines differ, in case
    the search text left lines out or made some up. On a tie the longer
    window wins: a changed first or last line is likelier than an invented
    one."""
    texts = [l.text for l in source_lines]
    size = len(search_lines)
    if len(texts) < size:
        return _FuzzyResult(None, _line_similarity(search_lines, texts))

    score = -1.0
    start = -1
    for i in range(0, len(texts) - size + 1):
        window_score = _line_similarity(search_lines, texts[i : i + size])
        if window_score > score:
            score = window_score
            start = i
    if score < threshold:
        return _FuzzyResult(None, score)

    first, last = start, start + size - 1
    distance = _line_distance(search_lines, texts[start : start + size])
    last_line = len(texts) - 1
    reach = math.floor(min(slack, len(texts)))
    for i in range(max(0, start - reach), min(last_line, start + reach) + 1):
        for j in range(max(i, start + size - 1 - reach), min(last_line, start + size - 1 + reach) + 1):
            d = _line_distance(search_lines, texts[i : j + 1])
            if d < distance or (d == distance and j - i > last - first):
                first, last, distance = i, j, d
    return _FuzzyResult((first, last), score)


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
        at = 1 if source.startswith("\ufeff") else 0
        # A replacement without a final newline would run into the first source line.
        glue = "\n" if replace != "" and not replace.endswith("\n") and len(source) > at else ""
        text = _with_eol(_to_lf(replace) + glue, _eol_at(source, 0))
        return _build_result(source, text, "empty-search", at, at, 1)

    # 1. exact
    exact_idx = source.find(search)
    if exact_idx != -1:
        # A one-line search says nothing about line endings, so match the source's.
        adapt = "\n" not in search and "\n" in source
        text = _with_eol(replace.replace("\r\n", "\n"), _eol_at(source, exact_idx)) if adapt else replace
        return _build_result(source, text, "exact", exact_idx, exact_idx + len(search), 1)
    # The same, for a search that differs from the source only in line endings.
    lf_search = _to_lf(search)
    lf_replace = _to_lf(replace)
    for eol in ("\r\n", "\n"):
        candidate = _with_eol(lf_search, eol)
        idx = -1 if candidate == "" else source.find(candidate)
        if idx != -1:
            text = _with_eol(lf_replace, _eol_at(source, idx))
            return _build_result(source, text, "exact", idx, idx + len(candidate), 1)

    source_lines = _get_lines(source)
    lines = lf_search.split("\n")
    # A final newline ends the last search line, it does not add an empty one.
    ends_nl = len(lines) > 1 and lines[-1] == ""
    if ends_nl:
        lines.pop()
    parsed = _Search(lines, ends_nl)

    def finish(first: int, last: int, text: str, strategy: str) -> EditResult:
        return _replace_lines(source, source_lines, parsed, first, last, text, strategy)

    # 2. trailing-ws
    tw = _slide_match(source_lines, lines, _strip_trailing)
    if tw != -1:
        return finish(tw, tw + len(lines) - 1, lf_replace, "trailing-ws")

    # 3. indent
    ind = _slide_match(source_lines, lines, _strip_leading)
    if ind != -1:
        pairs = [(line, source_lines[ind + i].text) for i, line in enumerate(lines)]
        return finish(ind, ind + len(lines) - 1, _reindent(lf_replace, pairs), "indent")

    # 4. anchor
    anc = _try_anchor(source_lines, lines, anchor_slack)
    if anc is not None:
        text = _reindent(
            lf_replace,
            [
                (lines[anc.first_idx], source_lines[anc.first].text),
                (lines[anc.last_idx], source_lines[anc.last].text),
            ],
        )
        text = _drop_outer_blank_lines(text, anc.first_idx, len(lines) - 1 - anc.last_idx)
        return finish(anc.first, anc.last, text, "anchor")

    # 5. fuzzy
    fz = _try_fuzzy(source_lines, lines, threshold, anchor_slack)
    if fz.match is not None:
        return finish(fz.match[0], fz.match[1], lf_replace, "fuzzy")

    return EditResult(ok=False, text=source, strategy=None, similarity=max(fz.score, 0), start=-1, end=-1)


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


def parse_blocks(text: str) -> List[Edit]:
    """Parse the conventional fenced search/replace block format:

    ```
    <<<<<<< SEARCH
    old code
    =======
    new code
    >>>>>>> REPLACE
    ```

    Tolerates 3+ marker characters and trailing text on marker lines. When
    the block has markers as long as its opening one, shorter runs are
    content, such as a Markdown `=====` underline or a Python `>>>` prompt.
    An unclosed block is skipped rather than treated as an error.

    Returns a list of `Edit` dataclass instances (not dicts).
    """
    lines = text.replace("\r\n", "\n").split("\n")
    blocks: List[Edit] = []
    i = 0
    while i < len(lines):
        size = _marker_size(lines[i], "<")
        found = (_find_block(lines, i, size) or _find_block(lines, i, 0)) if size else None
        if found is None:
            i += 1
            continue
        divider, end = found
        blocks.append(
            Edit(search="\n".join(lines[i + 1 : divider]), replace="\n".join(lines[divider + 1 : end]))
        )
        i = end + 1
    return blocks


def _marker_size(line: str, ch: str) -> int:
    """Length of the run of `ch` that opens the line, or 0 if it is shorter than 3."""
    n = len(line) - len(line.lstrip(ch))
    return n if n >= 3 else 0


_SEARCH_MARKER_RE = re.compile(r"<{3,}\s*SEARCH\b")


def _find_block(lines: List[str], open_: int, size: int) -> Optional[Tuple[int, int]]:
    """Find the divider and end marker of the block opened at lines[open_].
    With a `size`, only markers of that length count; with 0, any length does."""

    def is_marker(line: str, ch: str) -> bool:
        n = _marker_size(line, ch)
        return n == size if size > 0 else n > 0

    divider = -1
    for i in range(open_ + 1, len(lines)):
        line = lines[i]
        if is_marker(line, "<") or _SEARCH_MARKER_RE.match(line):
            return None
        if divider == -1:
            if is_marker(line, "="):
                divider = i
        elif is_marker(line, ">"):
            return divider, i
    return None
