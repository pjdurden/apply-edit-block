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

/** Split source into line records with char offsets, so a matched line range maps to [start, end). */
function getLines(source) {
  const lines = [];
  let offset = 0;
  for (const text of source.split('\n')) {
    const end = offset + text.length;
    lines.push({ text, start: offset, end });
    offset = end + 1; // account for the '\n' removed by split
  }
  return lines;
}

/** Build a successful EditResult by splicing replaceText into source at [start, end). */
function buildResult(source, replaceText, strategy, start, end, sim) {
  const text = source.slice(0, start) + replaceText + source.slice(end);
  return { ok: true, text, strategy, similarity: sim, start, end };
}

/** Slide a window matching searchLines against sourceLines line-by-line under a comparator. */
function slideMatch(sourceLines, searchLines, normalize) {
  const n = searchLines.length;
  if (sourceLines.length < n) return null;
  const normalizedSearch = searchLines.map(normalize);
  for (let i = 0; i <= sourceLines.length - n; i++) {
    let matched = true;
    for (let j = 0; j < n; j++) {
      if (normalize(sourceLines[i + j].text) !== normalizedSearch[j]) {
        matched = false;
        break;
      }
    }
    if (matched) {
      return { index: i, start: sourceLines[i].start, end: sourceLines[i + n - 1].end };
    }
  }
  return null;
}

/** Strategy 3: 'indent' — compare with leading whitespace stripped, then compute the shift. */
function tryIndent(sourceLines, searchLines) {
  const hit = slideMatch(sourceLines, searchLines, stripLeading);
  if (!hit) return null;
  const sourceIndent = leadingWs(sourceLines[hit.index].text).length;
  const searchIndent = leadingWs(searchLines[0]).length;
  return { start: hit.start, end: hit.end, delta: sourceIndent - searchIndent };
}

/** Apply a uniform indent shift to every non-blank line of the replacement. */
function applyIndentDelta(replace, delta) {
  if (delta === 0) return replace;
  const shiftLine = (line) => {
    if (line.trim() === '') return line;
    if (delta > 0) return ' '.repeat(delta) + line;
    return line.slice(Math.min(-delta, leadingWs(line).length));
  };
  return replace.split('\n').map(shiftLine).join('\n');
}

/** Strategy 4: 'anchor' — match on the first/last non-empty search lines with slack on the gap. */
function tryAnchor(sourceLines, searchLines, anchorSlack) {
  const nonEmptyIdxs = [];
  for (let i = 0; i < searchLines.length; i++) {
    if (searchLines[i].trim() !== '') nonEmptyIdxs.push(i);
  }
  if (nonEmptyIdxs.length === 0) return null;
  const firstIdx = nonEmptyIdxs[0];
  const lastIdx = nonEmptyIdxs[nonEmptyIdxs.length - 1];
  const firstLine = searchLines[firstIdx].trim();
  const lastLine = searchLines[lastIdx].trim();
  const expectedGap = lastIdx - firstIdx;
  for (let i = 0; i < sourceLines.length; i++) {
    if (sourceLines[i].text.trim() !== firstLine) continue;
    for (let j = i; j < sourceLines.length; j++) {
      if (sourceLines[j].text.trim() !== lastLine) continue;
      if (Math.abs(j - i - expectedGap) <= anchorSlack) {
        return { start: sourceLines[i].start, end: sourceLines[j].end };
      }
    }
  }
  return null;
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
  const linesA = a.split('\n');
  const linesB = b.split('\n');
  const maxLen = Math.max(linesA.length, linesB.length);
  return lcsLength(linesA, linesB) / maxLen;
}

/** Strategy 5: 'fuzzy' — slide a window and score it against the search text. */
function tryFuzzy(sourceLines, searchLines, threshold) {
  const searchText = searchLines.join('\n');
  const winSize = searchLines.length;
  if (sourceLines.length < winSize) {
    const whole = sourceLines.map((l) => l.text).join('\n');
    return { match: null, bestScore: similarity(searchText, whole) };
  }
  let bestScore = -1;
  let bestIndex = -1;
  for (let i = 0; i <= sourceLines.length - winSize; i++) {
    const windowText = sourceLines
      .slice(i, i + winSize)
      .map((l) => l.text)
      .join('\n');
    const score = similarity(searchText, windowText);
    if (score > bestScore) {
      bestScore = score;
      bestIndex = i;
    }
  }
  if (bestScore >= threshold) {
    const match = { start: sourceLines[bestIndex].start, end: sourceLines[bestIndex + winSize - 1].end };
    return { match, bestScore };
  }
  return { match: null, bestScore };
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
    return { ok: true, text: replace + source, strategy: 'empty-search', similarity: 1, start: 0, end: 0 };
  }

  // 1. exact
  const exactIdx = source.indexOf(edit.search);
  if (exactIdx !== -1) {
    return buildResult(source, replace, 'exact', exactIdx, exactIdx + edit.search.length, 1);
  }
  const sourceLines = getLines(source);
  const searchLines = edit.search.split('\n');

  // 2. trailing-ws
  const tw = slideMatch(sourceLines, searchLines, stripTrailing);
  if (tw) {
    const sim = similarity(edit.search, source.slice(tw.start, tw.end));
    return buildResult(source, replace, 'trailing-ws', tw.start, tw.end, sim);
  }
  // 3. indent
  const ind = tryIndent(sourceLines, searchLines);
  if (ind) {
    const sim = similarity(edit.search, source.slice(ind.start, ind.end));
    const adjusted = applyIndentDelta(replace, ind.delta);
    return buildResult(source, adjusted, 'indent', ind.start, ind.end, sim);
  }
  // 4. anchor
  const anc = tryAnchor(sourceLines, searchLines, anchorSlack);
  if (anc) {
    const sim = similarity(edit.search, source.slice(anc.start, anc.end));
    return buildResult(source, replace, 'anchor', anc.start, anc.end, sim);
  }
  // 5. fuzzy
  const fz = tryFuzzy(sourceLines, searchLines, threshold);
  if (fz.match) {
    const sim = similarity(edit.search, source.slice(fz.match.start, fz.match.end));
    return buildResult(source, replace, 'fuzzy', fz.match.start, fz.match.end, sim);
  }

  return { ok: false, text: source, strategy: null, similarity: Math.max(fz.bestScore, 0), start: -1, end: -1 };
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
 * The divider and end must match the opening width (3+ characters).
 * A SEARCH opener requires a REPLACE closer. Unclosed blocks are skipped.
 * @param {string} text
 * @returns {{search: string, replace: string}[]}
 */
export function parseBlocks(text) {
  const lines = text.split('\n');
  const blocks = [];
  const startRe = /^(<{3,})(?:\s+(SEARCH)(?=\s|$))?/;
  const dividerRe = /^={3,}/;
  const endRe = /^(>{3,})(?:\s+(REPLACE)(?=\s|$))?/;
  let width = 0;
  let labelled = false;
  let state = 'none'; // 'none' | 'search' | 'replace'
  let searchLines = [];
  let replaceLines = [];
  for (const line of lines) {
    const start = startRe.exec(line);
    if (start) {
      width = start[1].length;
      labelled = Boolean(start[2]);
      state = 'search';
      searchLines = [];
      replaceLines = [];
      continue;
    }
    if (state === 'search') {
      const divider = dividerRe.exec(line);
      if (divider && divider[0].length === width) {
        state = 'replace';
      } else {
        searchLines.push(line);
      }
      continue;
    }
    if (state === 'replace') {
      const end = endRe.exec(line);
      if (end && end[1].length === width && (!labelled || end[2])) {
        blocks.push({ search: searchLines.join('\n'), replace: replaceLines.join('\n') });
        state = 'none';
      } else {
        replaceLines.push(line);
      }
    }
  }

  return blocks;
}
