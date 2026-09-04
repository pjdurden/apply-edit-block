/** A search/replace edit block. */
export interface Edit {
  search: string;
  replace: string;
}

/** The strategy that matched, in ladder order, or null on failure. */
export type Strategy = 'exact' | 'trailing-ws' | 'indent' | 'anchor' | 'fuzzy' | 'empty-search' | null;

/** Result of applying a single edit block. */
export interface EditResult {
  ok: boolean;
  /** The edited source on success; the original source on failure. */
  text: string;
  strategy: Strategy;
  /** 1 on exact match; best similarity found (0..1) on failure. */
  similarity: number;
  /** Character offset of the match start in the original source, -1 on failure. */
  start: number;
  /** Character offset (exclusive) of the match end in the original source, -1 on failure. */
  end: number;
}

/** Result of applying an array of edits in sequence. */
export interface MultiResult {
  ok: boolean;
  text: string;
  results: EditResult[];
  applied: number;
}

export interface ApplyEditOptions {
  /**
   * For the 'anchor' strategy: max difference allowed between the source
   * line-gap and the search line-gap between the first/last non-empty lines.
   * @default 2
   */
  anchorSlack?: number;
  /**
   * For the 'fuzzy' strategy: minimum normalized similarity (0..1) required
   * to accept a window as a match.
   * @default 0.85
   */
  threshold?: number;
}

/**
 * Apply one search/replace edit block to source text, trying a ladder of
 * matching strategies from strict to fuzzy and stopping at the first success.
 */
export function applyEdit(source: string, edit: Edit, options?: ApplyEditOptions): EditResult;

/**
 * Apply an array of edits in order, each to the output of the previous one.
 * Stops at the first failure.
 */
export function applyEdits(source: string, edits: Edit[], options?: ApplyEditOptions): MultiResult;

/**
 * Parse the conventional `<<<<<<< SEARCH` / `=======` / `>>>>>>> REPLACE`
 * fenced block format into an array of edits. An unclosed block is skipped.
 */
export function parseBlocks(text: string): Edit[];

/**
 * Normalized line-level similarity between two strings, 0..1. Used by the
 * 'fuzzy' strategy, and exported so callers can reuse or tune against it.
 */
export function similarity(a: string, b: string): number;
