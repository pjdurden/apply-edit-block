/**
 * apply-edit-block
 * A standalone strategy ladder for applying "search/replace" edit blocks
 * (the kind coding agents emit) to source text, with graceful fallbacks
 * when the search text is not byte-exact.
 */

// Internal defaults. Plain data — edit freely if you fork this file.
const DEFAULT_OPTIONS = { anchorSlack: 2, threshold: 0.85 };

/** Strip trailing spaces/tabs from a line. */
function stripTrailing(line) {
  return line.replace(/[ \t]+$/, '');
}

/** Strip leading spaces/tabs from a line. */
function stripLeading(line) {
  return line.replace(/^[ \t]+/, '');
}

/** Return the leading whitespace substring of a line. */
function leadingWs(line) {
  return line.match(/^[ \t]*/)[0];
}

/**
 * Split source into line records with char offsets, so a matched line range maps
 * to [start, end). A CR before the LF counts as part of the line ending, and a
 * leading byte order mark as part of the file, so neither takes part in matching
 * or gets replaced.
 */
function getLines(source) {
  const lines = [];
  let offset = source.startsWith('\uFEFF') ? 1 : 0;
  for (const raw of source.slice(offset).split('\n')) {
    const text = raw.endsWith('\r') ? raw.slice(0, -1) : raw;
    lines.push({ text, start: offset, end: offset + text.length });
    offset += raw.length + 1; // account for the '\n' removed by split
  }
  return lines;
}

/** Normalize CRLF line endings, and a CR left at the very end, to plain LF. */
function toLf(text) {
  return text.replace(/\r\n/g, '\n').replace(/\r$/, '');
}

/** Rewrite the line endings of an LF-only text. */
function withEol(text, eol) {
  return eol === '\r\n' ? text.replace(/\n/g, '\r\n') : text;
}

/** The line ending source uses at the given offset (or just before it, on the last line). */
function eolAt(source, offset) {
  let i = source.indexOf('\n', offset);
  if (i === -1) i = source.lastIndexOf('\n');
  return i > 0 && source[i - 1] === '\r' ? '\r\n' : '\n';
}

/** Build a successful EditResult by splicing replaceText into source at [start, end). */
function buildResult(source, replaceText, strategy, start, end, sim) {
  const text = source.slice(0, start) + replaceText + source.slice(end);
  return { ok: true, text, strategy, similarity: sim, start, end };
}

/**
 * Build the EditResult for the line-based strategies, which replace the source
 * lines first..last. The line ending after the last one is left alone, unless the
 * search ended with a newline and the edit deletes the lines altogether.
 */
function replaceLines(source, sourceLines, search, first, last, replaceText, strategy) {
  const start = sourceLines[first].start;
  let end = sourceLines[last].end;
  let text = replaceText;
  if (search.endsNl) {
    if (text === '' && last + 1 < sourceLines.length) end = sourceLines[last + 1].start;
    if (text.endsWith('\n')) text = text.slice(0, -1);
  }
  const matched = sourceLines.slice(first, last + 1).map((l) => l.text);
  const sim = lineSimilarity(search.lines, matched);
  return buildResult(source, withEol(text, eolAt(source, start)), strategy, start, end, sim);
}

/** Index of the first source line where searchLines match line-by-line under a comparator, or -1. */
function slideMatch(sourceLines, searchLines, normalize) {
  const n = searchLines.length;
  const normalizedSource = sourceLines.map((l) => normalize(l.text));
  const normalizedSearch = searchLines.map(normalize);
  for (let i = 0; i <= sourceLines.length - n; i++) {
    if (normalizedSearch.every((line, j) => line === normalizedSource[i + j])) return i;
  }
  return -1;
}

/**
 * Re-indent the replacement the way the source is indented. `pairs` holds
 * [search line, source line] for lines known to correspond. A replacement line
 * whose indentation occurs in the search gets the source's indentation for it; any
 * other line is shifted by the same amount as the first pair.
 */
function reindent(replace, pairs) {
  const indents = pairs
    .filter(([searchLine]) => searchLine.trim() !== '')
    .map(([searchLine, sourceLine]) => [leadingWs(searchLine), leadingWs(sourceLine)]);
  if (indents.every(([from, to]) => from === to)) return replace;

  const known = new Map();
  for (const [from, to] of indents) {
    // Indentation that maps to two different ones tells us nothing.
    known.set(from, known.has(from) && known.get(from) !== to ? null : to);
  }
  const [from, to] = indents[0];
  const delta = to.length - from.length;
  const spacesPerTab = detectSpacesPerTab(indents);

  const shiftLine = (line) => {
    if (line.trim() === '') return line;
    const ws = leadingWs(line);
    const body = line.slice(ws.length);
    if (known.get(ws) != null) return known.get(ws) + body;
    if (spacesPerTab > 0 && /^ *$/.test(ws)) {
      const tabs = to.length + Math.trunc((ws.length - from.length) / spacesPerTab);
      return '\t'.repeat(Math.max(tabs, 0)) + body;
    }
    if (ws.startsWith(from)) return to + ws.slice(from.length) + body;
    if (delta > 0) return to.slice(0, delta) + line;
    return line.slice(Math.min(-delta, ws.length));
  };
  return replace.split('\n').map(shiftLine).join('\n');
}

/** How many search spaces stand for one source tab, or 0 if that is not what differs. */
function detectSpacesPerTab(indents) {
  if (!indents.every(([from, to]) => /^ *$/.test(from) && /^\t*$/.test(to))) return 0;
  const [from, to] = indents[0];
  const other = indents.find((pair) => pair[0] !== from && pair[1] !== to);
  const spaces = other ? other[0].length - from.length : from.length;
  const tabs = other ? other[1].length - to.length : to.length;
  const ratio = spaces / tabs;
  return Number.isInteger(ratio) && ratio > 0 ? ratio : 0;
}

/**
 * Strategy 4: 'anchor' — match on the first/last non-empty search lines with slack
 * on the gap. Of several candidates, the one whose interior resembles the search
 * most wins, then the one closest to the expected size, then the first.
 */
function tryAnchor(sourceLines, searchLines, anchorSlack) {
  const trimmedSearch = searchLines.map((l) => l.trim());
  const firstIdx = trimmedSearch.findIndex((l) => l !== '');
  if (firstIdx === -1) return null;
  let lastIdx = trimmedSearch.length - 1;
  while (trimmedSearch[lastIdx] === '') lastIdx--;
  const wanted = trimmedSearch.slice(firstIdx, lastIdx + 1);
  const trimmedSource = sourceLines.map((l) => l.text.trim());
  const gap = lastIdx - firstIdx;

  let best = null;
  for (let i = 0; i < trimmedSource.length; i++) {
    if (trimmedSource[i] !== wanted[0]) continue;
    const from = Math.max(i, Math.ceil(i + gap - anchorSlack));
    const to = Math.min(trimmedSource.length - 1, i + gap + anchorSlack);
    for (let j = from; j <= to; j++) {
      if (trimmedSource[j] !== wanted[gap]) continue;
      const score = lineSimilarity(wanted, trimmedSource.slice(i, j + 1));
      const off = Math.abs(j - i - gap);
      if (!best || score > best.score || (score === best.score && off < best.off)) {
        best = { first: i, last: j, score, off };
      }
    }
  }
  return best && { ...best, firstIdx, lastIdx };
}

/**
 * The anchor strategy matches from the first to the last non-empty search line, so
 * blank lines around those are not part of what gets replaced. Drop as many from
 * the replacement, or they would be added a second time.
 */
function dropOuterBlankLines(replace, leading, trailing) {
  const lines = replace.split('\n');
  for (; leading > 0 && lines.length > 1 && lines[0].trim() === ''; leading--) lines.shift();
  for (; trailing > 0 && lines.length > 1 && lines[lines.length - 1].trim() === ''; trailing--) lines.pop();
  return lines.join('\n');
}

/** Longest common subsequence length between two arrays, by element equality. */
function lcsLength(a, b) {
  const n = a.length;
  const m = b.length;
  const dp = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0));
  for (let i = 1; i <= n; i++) {
    for (let j = 1; j <= m; j++) {
      dp[i][j] = a[i - 1] === b[j - 1] ? dp[i - 1][j - 1] + 1 : Math.max(dp[i - 1][j], dp[i][j - 1]);
    }
  }
  return dp[n][m];
}

/**
 * Normalized line-level similarity between two strings, 0..1.
 * Computed as the longest-common-subsequence over the two line arrays,
 * divided by the longer array's length. Used by the 'fuzzy' strategy.
 * @param {string} a
 * @param {string} b
 * @returns {number}
 */
export function similarity(a, b) {
  return lineSimilarity(a.split('\n'), b.split('\n'));
}

/** similarity() for texts that are already split into lines. */
function lineSimilarity(linesA, linesB) {
  return lcsLength(linesA, linesB) / Math.max(linesA.length, linesB.length);
}

/** Line-level edit distance: how many lines were changed, added or removed. */
function lineDistance(a, b) {
  let prev = Array.from({ length: b.length + 1 }, (_, j) => j);
  for (let i = 1; i <= a.length; i++) {
    const row = [i];
    for (let j = 1; j <= b.length; j++) {
      const change = prev[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1);
      row.push(Math.min(change, prev[j] + 1, row[j - 1] + 1));
    }
    prev = row;
  }
  return prev[b.length];
}

/**
 * Strategy 5: 'fuzzy' — slide a window the size of the search text over the source
 * and score it. If the best window passes, its edges then move by up to `slack`
 * lines to where the fewest lines differ, in case the search text left lines out or
 * made some up. On a tie the longer window wins: a changed first or last line is
 * likelier than an invented one.
 */
function tryFuzzy(sourceLines, searchLines, threshold, slack) {
  const texts = sourceLines.map((l) => l.text);
  const size = searchLines.length;
  if (texts.length < size) return { match: null, score: lineSimilarity(searchLines, texts) };

  let score = -1;
  let start = -1;
  for (let i = 0; i <= texts.length - size; i++) {
    const windowScore = lineSimilarity(searchLines, texts.slice(i, i + size));
    if (windowScore > score) {
      score = windowScore;
      start = i;
    }
  }
  if (score < threshold) return { match: null, score };

  let match = { first: start, last: start + size - 1 };
  let distance = lineDistance(searchLines, texts.slice(start, start + size));
  const lastLine = texts.length - 1;
  const reach = Math.floor(Math.min(slack, texts.length));
  for (let i = Math.max(0, start - reach); i <= Math.min(lastLine, start + reach); i++) {
    for (let j = Math.max(i, start + size - 1 - reach); j <= Math.min(lastLine, start + size - 1 + reach); j++) {
      const d = lineDistance(searchLines, texts.slice(i, j + 1));
      if (d < distance || (d === distance && j - i > match.last - match.first)) {
        match = { first: i, last: j };
        distance = d;
      }
    }
  }
  return { match, score };
}

/**
 * Apply one search/replace edit block to source text, trying a ladder of
 * matching strategies from strict to fuzzy and stopping at the first success.
 * @param {string} source - the full file contents.
 * @param {{search: string, replace: string}} edit - the edit block.
 * @param {{anchorSlack?: number, threshold?: number}} [options]
 * @returns {{ok: boolean, text: string, strategy: string|null, similarity: number, start: number, end: number}}
 */
export function applyEdit(source, edit, options = {}) {
  if (typeof source !== 'string') throw new TypeError('source must be a string');
  if (!edit || typeof edit.search !== 'string') throw new TypeError('edit.search must be a string');

  const replace = typeof edit.replace === 'string' ? edit.replace : '';
  const anchorSlack = options.anchorSlack ?? DEFAULT_OPTIONS.anchorSlack;
  const threshold = options.threshold ?? DEFAULT_OPTIONS.threshold;
  if (edit.search === '') {
    const at = source.startsWith('\uFEFF') ? 1 : 0;
    // A replacement without a final newline would run into the first source line.
    const glue = replace !== '' && !replace.endsWith('\n') && source.length > at ? '\n' : '';
    const text = withEol(toLf(replace) + glue, eolAt(source, 0));
    return buildResult(source, text, 'empty-search', at, at, 1);
  }

  // 1. exact
  const exactIdx = source.indexOf(edit.search);
  if (exactIdx !== -1) {
    // A one-line search says nothing about line endings, so match the source's.
    const adapt = !edit.search.includes('\n') && source.includes('\n');
    const text = adapt ? withEol(replace.replace(/\r\n/g, '\n'), eolAt(source, exactIdx)) : replace;
    return buildResult(source, text, 'exact', exactIdx, exactIdx + edit.search.length, 1);
  }
  // The same, for a search that differs from the source only in line endings.
  const lfSearch = toLf(edit.search);
  const lfReplace = toLf(replace);
  for (const eol of ['\r\n', '\n']) {
    const search = withEol(lfSearch, eol);
    const idx = search === '' ? -1 : source.indexOf(search);
    if (idx !== -1) {
      const text = withEol(lfReplace, eolAt(source, idx));
      return buildResult(source, text, 'exact', idx, idx + search.length, 1);
    }
  }

  const sourceLines = getLines(source);
  const lines = lfSearch.split('\n');
  // A final newline ends the last search line, it does not add an empty one.
  const endsNl = lines.length > 1 && lines[lines.length - 1] === '';
  if (endsNl) lines.pop();
  const search = { lines, endsNl };
  const finish = (first, last, text, strategy) =>
    replaceLines(source, sourceLines, search, first, last, text, strategy);

  // 2. trailing-ws
  const tw = slideMatch(sourceLines, lines, stripTrailing);
  if (tw !== -1) return finish(tw, tw + lines.length - 1, lfReplace, 'trailing-ws');

  // 3. indent
  const ind = slideMatch(sourceLines, lines, stripLeading);
  if (ind !== -1) {
    const pairs = lines.map((line, i) => [line, sourceLines[ind + i].text]);
    return finish(ind, ind + lines.length - 1, reindent(lfReplace, pairs), 'indent');
  }
  // 4. anchor
  const anc = tryAnchor(sourceLines, lines, anchorSlack);
  if (anc) {
    const text = reindent(lfReplace, [
      [lines[anc.firstIdx], sourceLines[anc.first].text],
      [lines[anc.lastIdx], sourceLines[anc.last].text],
    ]);
    const trimmed = dropOuterBlankLines(text, anc.firstIdx, lines.length - 1 - anc.lastIdx);
    return finish(anc.first, anc.last, trimmed, 'anchor');
  }
  // 5. fuzzy
  const fz = tryFuzzy(sourceLines, lines, threshold, anchorSlack);
  if (fz.match) return finish(fz.match.first, fz.match.last, lfReplace, 'fuzzy');

  return { ok: false, text: source, strategy: null, similarity: Math.max(fz.score, 0), start: -1, end: -1 };
}

/**
 * Apply an array of edits in order, each to the output of the previous one.
 * Stops at the first failure.
 * @param {string} source - the full file contents.
 * @param {{search: string, replace: string}[]} edits
 * @param {{anchorSlack?: number, threshold?: number}} [options]
 * @returns {{ok: boolean, text: string, results: object[], applied: number}}
 */
export function applyEdits(source, edits, options = {}) {
  let text = source;
  const results = [];
  let applied = 0;
  for (const edit of edits) {
    const result = applyEdit(text, edit, options);
    results.push(result);
    if (!result.ok) {
      return { ok: false, text, results, applied };
    }
    text = result.text;
    applied++;
  }
  return { ok: true, text, results, applied };
}

/**
 * Parse the conventional fenced search/replace block format:
 * ```
 * <<<<<<< SEARCH
 * old code
 * =======
 * new code
 * >>>>>>> REPLACE
 * ```
 * Tolerates 3+ marker characters and trailing text on marker lines. When the
 * block has markers as long as its opening one, shorter runs are content, such as
 * a Markdown `=====` underline or a Python `>>>` prompt. An unclosed block is
 * skipped rather than treated as an error.
 * @param {string} text
 * @returns {{search: string, replace: string}[]}
 */
export function parseBlocks(text) {
  const lines = text.split(/\r?\n/);
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const size = markerSize(lines[i], '<');
    const found = size > 0 && (findBlock(lines, i, size) ?? findBlock(lines, i, 0));
    if (!found) {
      i++;
      continue;
    }
    blocks.push({
      search: lines.slice(i + 1, found.divider).join('\n'),
      replace: lines.slice(found.divider + 1, found.end).join('\n'),
    });
    i = found.end + 1;
  }
  return blocks;
}

/** Length of the run of `ch` that opens the line, or 0 if it is shorter than 3. */
function markerSize(line, ch) {
  let n = 0;
  while (line[n] === ch) n++;
  return n >= 3 ? n : 0;
}

/**
 * Find the divider and end marker of the block opened at lines[open]. With a
 * `size`, only markers of that length count; with 0, any length does.
 */
function findBlock(lines, open, size) {
  const isMarker = (line, ch) => {
    const n = markerSize(line, ch);
    return size > 0 ? n === size : n > 0;
  };
  let divider = -1;
  for (let i = open + 1; i < lines.length; i++) {
    if (isMarker(lines[i], '<') || /^<{3,}\s*SEARCH\b/.test(lines[i])) return null;
    if (divider === -1) {
      if (isMarker(lines[i], '=')) divider = i;
    } else if (isMarker(lines[i], '>')) {
      return { divider, end: i };
    }
  }
  return null;
}
