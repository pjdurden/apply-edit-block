import { test } from 'node:test';
import assert from 'node:assert/strict';
import { applyEdit, applyEdits, parseBlocks, similarity } from '../index.js';

test('exact match reports strategy exact and similarity 1', () => {
  const source = 'const x = 1;\nconst y = 2;\n';
  const result = applyEdit(source, { search: 'const x = 1;\n', replace: 'const x = 100;\n' });
  assert.equal(result.ok, true);
  assert.equal(result.strategy, 'exact');
  assert.equal(result.similarity, 1);
  assert.equal(result.text, 'const x = 100;\nconst y = 2;\n');
  assert.equal(result.start, 0);
  assert.equal(result.end, 13);
});

test('trailing whitespace in search matches via trailing-ws', () => {
  const source = 'function foo() {\n  return 1;\n}\n';
  const search = 'function foo() {   \n  return 1;  \n}\n';
  const result = applyEdit(source, { search, replace: 'function foo() {\n  return 2;\n}\n' });
  assert.equal(result.ok, true);
  assert.equal(result.strategy, 'trailing-ws');
  assert.equal(result.text, 'function foo() {\n  return 2;\n}\n');
});

test('indent mismatch matches via indent and re-applies source indentation', () => {
  const source = '      if (x) {\n        doThing();\n      }\n';
  const search = '  if (x) {\n    doThing();\n  }';
  const replace = '  if (x) {\n    doOther();\n\n    doMore();\n  }';
  const result = applyEdit(source, { search, replace });
  assert.equal(result.ok, true);
  assert.equal(result.strategy, 'indent');
  assert.equal(
    result.text,
    '      if (x) {\n        doOther();\n\n        doMore();\n      }\n'
  );
});

test('indent strategy leaves blank replacement lines blank', () => {
  const source = '    a();\n    b();\n';
  const search = 'a();\nb();';
  const replace = 'a();\n\nb();';
  const result = applyEdit(source, { search, replace });
  assert.equal(result.strategy, 'indent');
  assert.equal(result.text, '    a();\n\n    b();\n');
});

test('indent strategy handles a negative delta by stripping leading spaces', () => {
  const source = 'a();\nb();\n';
  const search = '    a();\n    b();';
  const replace = '    a();\n    c();';
  const result = applyEdit(source, { search, replace });
  assert.equal(result.strategy, 'indent');
  assert.equal(result.text, 'a();\nc();\n');
});

test('anchor strategy matches on first/last non-empty lines when the middle differs', () => {
  const source = [
    'function calc(a, b) {',
    '  const sum = a + b;',
    '  const product = a * b;',
    '  return sum + product;',
    '}',
  ].join('\n');
  const search = [
    'function calc(a, b) {',
    '  // a different comment entirely',
    '  return sum + product;',
    '}',
  ].join('\n');
  const result = applyEdit(source, { search, replace: 'function calc(a, b) {\n  return 0;\n}' });
  assert.equal(result.ok, true);
  assert.equal(result.strategy, 'anchor');
  assert.equal(result.text, 'function calc(a, b) {\n  return 0;\n}');
});

test('anchor strategy respects anchorSlack on the line-count gap', () => {
  const source = ['START', 'a', 'b', 'c', 'd', 'e', 'END'].join('\n');
  const search = ['START', 'x', 'END'].join('\n'); // gap 1 in search vs gap 5 in source
  const failure = applyEdit(source, { search, replace: 'GONE' }, { anchorSlack: 2 });
  assert.equal(failure.strategy, null);
  const success = applyEdit(source, { search, replace: 'GONE' }, { anchorSlack: 5 });
  assert.equal(success.strategy, 'anchor');
  assert.equal(success.text, 'GONE');
});

test('a one-word typo inside a 10-line block matches via fuzzy', () => {
  const lines = [];
  for (let i = 1; i <= 10; i++) lines.push(`  line${i} = ${i};`);
  const source = lines.join('\n');
  const searchLines = lines.slice();
  searchLines[0] = searchLines[0].replace('line1', 'lyne1'); // typo breaks the anchor too
  const result = applyEdit(source, { search: searchLines.join('\n'), replace: 'REPLACED_BLOCK' });
  assert.equal(result.ok, true);
  assert.equal(result.strategy, 'fuzzy');
  assert.equal(result.text, 'REPLACED_BLOCK');
  assert.ok(result.similarity >= 0.85 && result.similarity < 1);
});

test('fuzzy strategy respects the threshold option', () => {
  const lines = [];
  for (let i = 1; i <= 10; i++) lines.push(`  line${i} = ${i};`);
  const source = lines.join('\n');
  const searchLines = lines.slice();
  searchLines[0] = 'lyne1 = totally different content here';
  const search = searchLines.join('\n');
  const result = applyEdit(source, { search, replace: 'X' }, { threshold: 0.95 });
  assert.equal(result.ok, false);
  assert.ok(result.similarity < 0.95);
});

test('garbage search text fails cleanly', () => {
  const source = 'const a = 1;\nconst b = 2;\n';
  const result = applyEdit(source, { search: 'totally unrelated garbage §§§', replace: 'x' });
  assert.equal(result.ok, false);
  assert.equal(result.text, source);
  assert.equal(result.strategy, null);
  assert.equal(result.start, -1);
  assert.equal(result.end, -1);
  assert.ok(result.similarity >= 0 && result.similarity < 1);
});

test('empty search string prepends the replacement', () => {
  const source = 'body\n';
  const result = applyEdit(source, { search: '', replace: 'header\n' });
  assert.equal(result.ok, true);
  assert.equal(result.strategy, 'empty-search');
  assert.equal(result.similarity, 1);
  assert.equal(result.start, 0);
  assert.equal(result.end, 0);
  assert.equal(result.text, 'header\nbody\n');
});

test('applyEdit throws TypeError for non-string source or search', () => {
  assert.throws(() => applyEdit(42, { search: 'a', replace: 'b' }), TypeError);
  assert.throws(() => applyEdit('src', { search: 42, replace: 'b' }), TypeError);
});

test('parseBlocks returns two blocks in order', () => {
  const text = [
    '<<<<<<< SEARCH',
    'foo1',
    '=======',
    'bar1',
    '>>>>>>> REPLACE',
    'unrelated text in between',
    '<<<<<<<<< SEARCH extra',
    'foo2',
    '========= extra',
    'bar2',
    '>>>>>>>>> REPLACE extra',
  ].join('\n');
  const blocks = parseBlocks(text);
  assert.equal(blocks.length, 2);
  assert.deepEqual(blocks[0], { search: 'foo1', replace: 'bar1' });
  assert.deepEqual(blocks[1], { search: 'foo2', replace: 'bar2' });
});

test('parseBlocks keeps doctest prompts, even with three-character fences', () => {
  const replace = 'Example:\n>>> f(1)\n2';
  for (const width of [3, 7]) {
    const text = ['<'.repeat(width) + ' SEARCH', 'old', '='.repeat(width),
      replace, '>'.repeat(width) + ' REPLACE'].join('\n');
    assert.deepEqual(parseBlocks(text), [{ search: 'old', replace }]);
  }
});

test('parseBlocks keeps shorter and longer heading underlines in the search', () => {
  const search = 'Title\n=====\nLong title\n==========';
  const text = ['<<<<<<< SEARCH', search, '=======', 'new', '>>>>>>> REPLACE'].join('\n');
  assert.deepEqual(parseBlocks(text), [{ search, replace: 'new' }]);
});

test('parseBlocks still accepts unlabelled fences and checks the closing width', () => {
  const text = '<<<\nold\n===\n>>>>\nnew\n>>>';
  assert.deepEqual(parseBlocks(text), [{ search: 'old', replace: '>>>>\nnew' }]);
});

test('parseBlocks resets the width and label after an unclosed block', () => {
  const text = '<<< SEARCH\nold\n===\nnew\n>>> REPLACEMENT\n<<<<\nx\n====\ny\n>>>>';
  assert.deepEqual(parseBlocks(text), [{ search: 'x', replace: 'y' }]);
});

test('parseBlocks skips an unclosed block and returns []', () => {
  const text = ['<<<<<<< SEARCH', 'foo', '=======', 'bar'].join('\n');
  assert.deepEqual(parseBlocks(text), []);
});

test('parseBlocks returns [] when there are no blocks', () => {
  assert.deepEqual(parseBlocks('just some plain text\nwith no markers'), []);
});

test('applyEdits stops at the first failure and reports applied', () => {
  const source = 'aaa\nbbb\nccc\n';
  const edits = [
    { search: 'aaa', replace: 'AAA' },
    { search: 'not-there-at-all', replace: 'X' },
    { search: 'ccc', replace: 'CCC' },
  ];
  const result = applyEdits(source, edits);
  assert.equal(result.ok, false);
  assert.equal(result.applied, 1);
  assert.equal(result.text, 'AAA\nbbb\nccc\n');
  assert.equal(result.results.length, 2);
  assert.equal(result.results[0].ok, true);
  assert.equal(result.results[1].ok, false);
});

test('applyEdits applies every edit in sequence when all succeed', () => {
  const source = 'aaa\nbbb\nccc\n';
  const edits = [
    { search: 'aaa', replace: 'AAA' },
    { search: 'bbb', replace: 'BBB' },
    { search: 'ccc', replace: 'CCC' },
  ];
  const result = applyEdits(source, edits);
  assert.equal(result.ok, true);
  assert.equal(result.applied, 3);
  assert.equal(result.text, 'AAA\nBBB\nCCC\n');
});

test('similarity is 1 for identical strings and lower for different ones', () => {
  assert.equal(similarity('a\nb\nc', 'a\nb\nc'), 1);
  assert.ok(similarity('a\nb\nc', 'x\ny\nz') < 1);
  assert.equal(similarity('', ''), 1);
});

test('similarity is the exact function used to score the fuzzy strategy', () => {
  const source = ['  line1 = 1;', '  line2 = 2;', '  line3 = 2;'].join('\n');
  const search = ['  line1 = 1;', '  line2 = 2;', '  line3 = 99;'].join('\n');
  const result = applyEdit(source, { search, replace: 'X' }, { threshold: 0.5 });
  const expected = similarity(search, source);
  assert.equal(result.similarity, expected);
});
