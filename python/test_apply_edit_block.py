"""Tests for apply_edit_block, ported one for one from the JavaScript
test suite at ../test/apply-edit-block.test.js, plus the extra indent
cases specified for this port."""

import unittest

from apply_edit_block import Edit, apply_edit, apply_edits, parse_blocks, similarity


class ApplyEditTest(unittest.TestCase):
    def test_exact_match_reports_strategy_exact_and_similarity_1(self):
        source = "const x = 1;\nconst y = 2;\n"
        result = apply_edit(source, {"search": "const x = 1;\n", "replace": "const x = 100;\n"})
        self.assertEqual(result.ok, True)
        self.assertEqual(result.strategy, "exact")
        self.assertEqual(result.similarity, 1)
        self.assertEqual(result.text, "const x = 100;\nconst y = 2;\n")
        self.assertEqual(result.start, 0)
        self.assertEqual(result.end, 13)

    def test_trailing_whitespace_in_search_matches_via_trailing_ws(self):
        source = "function foo() {\n  return 1;\n}\n"
        search = "function foo() {   \n  return 1;  \n}\n"
        result = apply_edit(source, {"search": search, "replace": "function foo() {\n  return 2;\n}\n"})
        self.assertEqual(result.ok, True)
        self.assertEqual(result.strategy, "trailing-ws")
        self.assertEqual(result.text, "function foo() {\n  return 2;\n}\n")

    def test_indent_mismatch_matches_via_indent_and_reapplies_source_indentation(self):
        source = "      if (x) {\n        doThing();\n      }\n"
        search = "  if (x) {\n    doThing();\n  }"
        replace = "  if (x) {\n    doOther();\n\n    doMore();\n  }"
        result = apply_edit(source, {"search": search, "replace": replace})
        self.assertEqual(result.ok, True)
        self.assertEqual(result.strategy, "indent")
        self.assertEqual(
            result.text,
            "      if (x) {\n        doOther();\n\n        doMore();\n      }\n",
        )

    def test_indent_strategy_leaves_blank_replacement_lines_blank(self):
        source = "    a();\n    b();\n"
        search = "a();\nb();"
        replace = "a();\n\nb();"
        result = apply_edit(source, {"search": search, "replace": replace})
        self.assertEqual(result.strategy, "indent")
        self.assertEqual(result.text, "    a();\n\n    b();\n")

    def test_indent_strategy_handles_negative_delta_by_stripping_leading_spaces(self):
        source = "a();\nb();\n"
        search = "    a();\n    b();"
        replace = "    a();\n    c();"
        result = apply_edit(source, {"search": search, "replace": replace})
        self.assertEqual(result.strategy, "indent")
        self.assertEqual(result.text, "a();\nc();\n")

    def test_anchor_strategy_matches_on_first_last_nonempty_lines_when_middle_differs(self):
        source = "\n".join(
            [
                "function calc(a, b) {",
                "  const sum = a + b;",
                "  const product = a * b;",
                "  return sum + product;",
                "}",
            ]
        )
        search = "\n".join(
            [
                "function calc(a, b) {",
                "  // a different comment entirely",
                "  return sum + product;",
                "}",
            ]
        )
        result = apply_edit(source, {"search": search, "replace": "function calc(a, b) {\n  return 0;\n}"})
        self.assertEqual(result.ok, True)
        self.assertEqual(result.strategy, "anchor")
        self.assertEqual(result.text, "function calc(a, b) {\n  return 0;\n}")

    def test_anchor_strategy_respects_anchor_slack_on_line_count_gap(self):
        source = "\n".join(["START", "a", "b", "c", "d", "e", "END"])
        search = "\n".join(["START", "x", "END"])  # gap 1 in search vs gap 5 in source
        failure = apply_edit(source, {"search": search, "replace": "GONE"}, anchor_slack=2)
        self.assertEqual(failure.strategy, None)
        success = apply_edit(source, {"search": search, "replace": "GONE"}, anchor_slack=5)
        self.assertEqual(success.strategy, "anchor")
        self.assertEqual(success.text, "GONE")

    def test_one_word_typo_inside_10_line_block_matches_via_fuzzy(self):
        lines = [f"  line{i} = {i};" for i in range(1, 11)]
        source = "\n".join(lines)
        search_lines = lines[:]
        search_lines[0] = search_lines[0].replace("line1", "lyne1")  # typo breaks the anchor too
        result = apply_edit(source, {"search": "\n".join(search_lines), "replace": "REPLACED_BLOCK"})
        self.assertEqual(result.ok, True)
        self.assertEqual(result.strategy, "fuzzy")
        self.assertEqual(result.text, "REPLACED_BLOCK")
        self.assertTrue(result.similarity >= 0.85 and result.similarity < 1)

    def test_fuzzy_strategy_respects_the_threshold_option(self):
        lines = [f"  line{i} = {i};" for i in range(1, 11)]
        source = "\n".join(lines)
        search_lines = lines[:]
        search_lines[0] = "lyne1 = totally different content here"
        search = "\n".join(search_lines)
        result = apply_edit(source, {"search": search, "replace": "X"}, threshold=0.95)
        self.assertEqual(result.ok, False)
        self.assertTrue(result.similarity < 0.95)

    def test_garbage_search_text_fails_cleanly(self):
        source = "const a = 1;\nconst b = 2;\n"
        result = apply_edit(source, {"search": "totally unrelated garbage §§§", "replace": "x"})
        self.assertEqual(result.ok, False)
        self.assertEqual(result.text, source)
        self.assertEqual(result.strategy, None)
        self.assertEqual(result.start, -1)
        self.assertEqual(result.end, -1)
        self.assertTrue(result.similarity >= 0 and result.similarity < 1)

    def test_empty_search_string_prepends_the_replacement(self):
        source = "body\n"
        result = apply_edit(source, {"search": "", "replace": "header\n"})
        self.assertEqual(result.ok, True)
        self.assertEqual(result.strategy, "empty-search")
        self.assertEqual(result.similarity, 1)
        self.assertEqual(result.start, 0)
        self.assertEqual(result.end, 0)
        self.assertEqual(result.text, "header\nbody\n")

    def test_apply_edit_raises_typeerror_for_non_string_source_or_search(self):
        with self.assertRaises(TypeError):
            apply_edit(42, {"search": "a", "replace": "b"})
        with self.assertRaises(TypeError):
            apply_edit("src", {"search": 42, "replace": "b"})

    def test_apply_edit_accepts_edit_dataclass_as_well_as_dict(self):
        source = "const x = 1;\n"
        result = apply_edit(source, Edit(search="const x = 1;\n", replace="const x = 2;\n"))
        self.assertEqual(result.ok, True)
        self.assertEqual(result.text, "const x = 2;\n")

    def test_parse_blocks_returns_two_blocks_in_order(self):
        text = "\n".join(
            [
                "<<<<<<< SEARCH",
                "foo1",
                "=======",
                "bar1",
                ">>>>>>> REPLACE",
                "unrelated text in between",
                "<<<<<<<<< SEARCH extra",
                "foo2",
                "========= extra",
                "bar2",
                ">>>>>>>>> REPLACE extra",
            ]
        )
        blocks = parse_blocks(text)
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[0], Edit(search="foo1", replace="bar1"))
        self.assertEqual(blocks[1], Edit(search="foo2", replace="bar2"))

    def test_parse_blocks_keeps_doctest_prompts(self):
        replace = "Example:\n>>> f(1)\n2"
        for width in (3, 7):
            with self.subTest(width=width):
                text = "\n".join(
                    ["<" * width + " SEARCH", "old", "=" * width, replace, ">" * width + " REPLACE"]
                )
                self.assertEqual(parse_blocks(text), [Edit(search="old", replace=replace)])

    def test_parse_blocks_keeps_shorter_and_longer_heading_underlines(self):
        search = "Title\n=====\nLong title\n=========="
        text = "\n".join(["<<<<<<< SEARCH", search, "=======", "new", ">>>>>>> REPLACE"])
        self.assertEqual(parse_blocks(text), [Edit(search=search, replace="new")])

    def test_parse_blocks_accepts_unlabelled_fences_and_checks_closing_width(self):
        text = "<<<\nold\n===\n>>>>\nnew\n>>>"
        self.assertEqual(parse_blocks(text), [Edit(search="old", replace=">>>>\nnew")])

    def test_parse_blocks_resets_width_and_label_after_an_unclosed_block(self):
        text = "<<< SEARCH\nold\n===\nnew\n>>> REPLACEMENT\n<<<<\nx\n====\ny\n>>>>"
        self.assertEqual(parse_blocks(text), [Edit(search="x", replace="y")])

    def test_parse_blocks_skips_an_unclosed_block_and_returns_empty(self):
        text = "\n".join(["<<<<<<< SEARCH", "foo", "=======", "bar"])
        self.assertEqual(parse_blocks(text), [])

    def test_parse_blocks_returns_empty_when_there_are_no_blocks(self):
        self.assertEqual(parse_blocks("just some plain text\nwith no markers"), [])

    def test_apply_edits_stops_at_the_first_failure_and_reports_applied(self):
        source = "aaa\nbbb\nccc\n"
        edits = [
            {"search": "aaa", "replace": "AAA"},
            {"search": "not-there-at-all", "replace": "X"},
            {"search": "ccc", "replace": "CCC"},
        ]
        result = apply_edits(source, edits)
        self.assertEqual(result.ok, False)
        self.assertEqual(result.applied, 1)
        self.assertEqual(result.text, "AAA\nbbb\nccc\n")
        self.assertEqual(len(result.results), 2)
        self.assertEqual(result.results[0].ok, True)
        self.assertEqual(result.results[1].ok, False)

    def test_apply_edits_applies_every_edit_in_sequence_when_all_succeed(self):
        source = "aaa\nbbb\nccc\n"
        edits = [
            {"search": "aaa", "replace": "AAA"},
            {"search": "bbb", "replace": "BBB"},
            {"search": "ccc", "replace": "CCC"},
        ]
        result = apply_edits(source, edits)
        self.assertEqual(result.ok, True)
        self.assertEqual(result.applied, 3)
        self.assertEqual(result.text, "AAA\nBBB\nCCC\n")

    def test_similarity_is_1_for_identical_strings_and_lower_for_different_ones(self):
        self.assertEqual(similarity("a\nb\nc", "a\nb\nc"), 1)
        self.assertTrue(similarity("a\nb\nc", "x\ny\nz") < 1)
        self.assertEqual(similarity("", ""), 1)

    def test_similarity_is_the_exact_function_used_to_score_the_fuzzy_strategy(self):
        source = "\n".join(["  line1 = 1;", "  line2 = 2;", "  line3 = 2;"])
        search = "\n".join(["  line1 = 1;", "  line2 = 2;", "  line3 = 99;"])
        result = apply_edit(source, {"search": search, "replace": "X"}, threshold=0.5)
        expected = similarity(search, source)
        self.assertEqual(result.similarity, expected)

    # --- extra indent cases specified for this port, checked character for character ---

    def test_indent_strategy_positive_delta_with_nested_block_char_for_char(self):
        source = "      if (cond) {\n        doStuff();\n      }\n"
        search = "  if (cond) {\n    doStuff();\n  }"
        replace = "  if (cond) {\n    doOther();\n\n    if (nested) {\n      doNested();\n    }\n  }"
        result = apply_edit(source, {"search": search, "replace": replace})
        self.assertEqual(result.strategy, "indent")
        expected = (
            "      if (cond) {\n        doOther();\n\n        if (nested) {\n"
            "          doNested();\n        }\n      }\n"
        )
        self.assertEqual(result.text, expected)

    def test_indent_strategy_negative_delta_with_nested_block_char_for_char(self):
        source = "  if (cond) {\n    doStuff();\n  }\n"
        search = "      if (cond) {\n        doStuff();\n      }"
        replace = "      if (cond) {\n        doOther();\n\n        if (nested) {\n          doNested();\n        }\n      }"
        result = apply_edit(source, {"search": search, "replace": replace})
        self.assertEqual(result.strategy, "indent")
        expected = "  if (cond) {\n    doOther();\n\n    if (nested) {\n      doNested();\n    }\n  }\n"
        self.assertEqual(result.text, expected)


if __name__ == "__main__":
    unittest.main()
