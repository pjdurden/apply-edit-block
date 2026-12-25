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


# (what, source, search, replace, strategy, expected text)
REGRESSIONS = [
    (
        "LF edit on a CRLF file keeps CRLF and does not corrupt the interior",
        "a\r\nb\r\nc\r\n",
        "a\nb",
        "x\ny\nz",
        "exact",
        "x\r\ny\r\nz\r\nc\r\n",
    ),
    (
        "one-line search on a CRLF file inserts CRLF",
        "a\r\nb\r\n",
        "b",
        "x\ny",
        "exact",
        "a\r\nx\r\ny\r\n",
    ),
    (
        "CRLF edit on an LF file keeps LF",
        "a\nb\nc\n",
        "a\r\nb\r\n",
        "x\r\n",
        "exact",
        "x\nc\n",
    ),
    (
        "trailing whitespace and CRLF together",
        "a\r\nb\r\nc",
        "a \nb",
        "x\ny",
        "trailing-ws",
        "x\r\ny\r\nc",
    ),
    (
        "search ending in a newline adds no blank line",
        "a\nb\nc\n",
        "a \nb\n",
        "x\ny\n",
        "trailing-ws",
        "x\ny\nc\n",
    ),
    (
        "search ending in a newline with an empty replacement deletes the lines",
        "a\nb\nc\n",
        "a \nb\n",
        "",
        "trailing-ws",
        "c\n",
    ),
    (
        "tab-indented source gets tabs, not spaces",
        "{\n\tif (a) {\n\t\tb();\n\t}\n}\n",
        "if (a) {\n\tb();\n}",
        "if (a) {\n\tb();\n\tc();\n}",
        "indent",
        "{\n\tif (a) {\n\t\tb();\n\t\tc();\n\t}\n}\n",
    ),
    (
        "space-indented edit on a tab-indented source",
        "\tif (a) {\n\t\tb();\n\t}\n",
        "    if (a) {\n        b();\n    }",
        "    if (a) {\n        if (c) {\n            b();\n        }\n    }",
        "indent",
        "\tif (a) {\n\t\tif (c) {\n\t\t\tb();\n\t\t}\n\t}\n",
    ),
    (
        "2-space edit on a 4-space source",
        "    if (a) {\n        b();\n    }\n",
        "  if (a) {\n    b();\n  }",
        "  if (a) {\n    c();\n  }",
        "indent",
        "    if (a) {\n        c();\n    }\n",
    ),
    (
        "a leading blank search line does not lose the indentation",
        "\n    a\n    b\n",
        "\na\nb",
        "\nx\ny",
        "indent",
        "\n    x\n    y\n",
    ),
    (
        "anchor picks the closing line that fits, not the first one in reach",
        "if (x) {\n  if (y) {\n  a;\n}\n  old;\n}\nend\n",
        "if (x) {\n  if (y) {\n  a;\n}\n  typo;\n}",
        "new",
        "anchor",
        "new\nend\n",
    ),
    (
        "anchor picks the candidate whose interior matches",
        "try {\n  one();\n  uno();\n}\ntry {\n  two();\n  dos();\n}\n",
        "try {\n  two();\n  typo();\n}",
        "new",
        "anchor",
        "try {\n  one();\n  uno();\n}\nnew\n",
    ),
    (
        "anchor re-indents the replacement",
        "class A:\n    def f(self):\n        x = 1\n        return x\n",
        "def f(self):\n    y = 1\n    return x",
        "def f(self):\n    return 2",
        "anchor",
        "class A:\n    def f(self):\n        return 2\n",
    ),
    (
        "anchor does not add outer blank lines twice",
        "p\n\nf {\n  a\n}\nq\n",
        "\nf {\n  typo\n}",
        "\ng",
        "anchor",
        "p\n\ng\nq\n",
    ),
    (
        "a byte order mark survives a whitespace match",
        "\ufeffa\nb\n",
        "a \nb",
        "x\ny",
        "trailing-ws",
        "\ufeffx\ny\n",
    ),
    (
        "empty search does not glue the replacement to the first line",
        "body\n",
        "",
        "header",
        "empty-search",
        "header\nbody\n",
    ),
    (
        "fuzzy covers a source line the search left out",
        "start\nl1\nl2\nl3\nl4\nl5\nl6\nl7\nl8\nl9\nl10\nl11\nl12\nl13\nl14\nl15\nl16\nl17\nl18\nl19\nl20\nend\nafter\n",
        "begin\nl1\nl2\nl3\nl4\nl5\nl6\nl7\nl8\nl9\nl11\nl12\nl13\nl14\nl15\nl16\nl17\nl18\nl19\nl20\nend",
        "new",
        "fuzzy",
        "new\nafter\n",
    ),
]


class RegressionTests(unittest.TestCase):
    def test_apply_edit_regressions(self):
        for what, source, search, replace, strategy, expected in REGRESSIONS:
            with self.subTest(what):
                result = apply_edit(source, {"search": search, "replace": replace})
                self.assertEqual(result.text, expected)
                self.assertEqual(result.strategy, strategy)

    def test_parse_blocks_keeps_shorter_marker_like_lines_as_content(self):
        edits = [
            Edit("Title\n=====", "New title\n========="),
            Edit(">>> f(1)\n1", ">>> f(2)\n2\n<<< not a marker"),
        ]
        text = "\n".join(
            f"<<<<<<< SEARCH\n{e.search}\n=======\n{e.replace}\n>>>>>>> REPLACE" for e in edits
        )
        self.assertEqual(parse_blocks(text), edits)

    def test_parse_blocks_still_accepts_markers_of_uneven_length(self):
        text = "<<<<<<< SEARCH\na\n=====\nb\n>>>>>\n<<<<< SEARCH\nc\n===\nd\n>>>>>>>>\n"
        self.assertEqual(parse_blocks(text), [Edit("a", "b"), Edit("c", "d")])

    def test_parse_blocks_reads_a_crlf_patch(self):
        edits = parse_blocks("<<<<<<< SEARCH\r\nb\r\n=======\r\nx\r\ny\r\n>>>>>>> REPLACE\r\n")
        self.assertEqual(edits, [Edit("b", "x\ny")])
        self.assertEqual(apply_edits("a\nb\n", edits).text, "a\nx\ny\n")
        self.assertEqual(apply_edits("a\r\nb\r\n", edits).text, "a\r\nx\r\ny\r\n")


if __name__ == "__main__":
    unittest.main()
