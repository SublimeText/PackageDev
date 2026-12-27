"""Tests for completions of definitions inherited via `extends`."""

import html
import json
import re
from textwrap import dedent
from unittest.mock import patch

import sublime
from PackageDev.plugins.lib import syntax_paths
from PackageDev.plugins.syntax_dev.completions import SyntaxDefCompletionsListener
from PackageDev.plugins.syntax_dev.inheritance import inherited_syntaxes
from unittesting import DeferrableTestCase

FOLDER = "Packages/Fake"


def syntax(extends=None, body=""):
    header = "%YAML 1.2\n---\n"
    if extends is not None:
        header += f"extends: {extends}\n"
    return header + dedent(body)


def fake_resources(resources):
    """Serve `resources` below `FOLDER` from memory, load anything else as usual."""
    real_load_resource = sublime.load_resource

    def load_resource(path):
        if not path.startswith(FOLDER):
            return real_load_resource(path)
        try:
            return resources[path]
        except KeyError:
            raise FileNotFoundError(path)

    return patch.object(sublime, "load_resource", load_resource)


def paths(result):
    return [path.rpartition("/")[2] for path, _ in result]


class InheritedSyntaxesTests(DeferrableTestCase):
    def test_reads_definitions_with_line_numbers(self):
        base = syntax(body="""\
            variables:
              ident: '[a-z]+'
              'quoted': x
            contexts:
              main:
                - match: a
                  branch_point: first
                  branch: [one, two]
              other:
                - match: b
                  push:
                    - match: c
                      branch_point: nested
                      branch: [one, two]
            """)
        with fake_resources({"Packages/Fake/Base.sublime-syntax": base}):
            ((_, result),) = inherited_syntaxes(["Base.sublime-syntax"], FOLDER)

        self.assertEqual(result.variables, (("ident", 4), ("quoted", 5)))
        self.assertEqual(result.contexts, (("main", 7), ("other", 11)))
        self.assertEqual(result.branch_points, (("first", 9), ("nested", 15)))

    def test_order_of_precedence(self):
        resources = {
            "Packages/Fake/JS.sublime-syntax": syntax(),
            "Packages/Fake/TS.sublime-syntax": syntax("Packages/Fake/JS.sublime-syntax"),
            "Packages/Fake/JSX.sublime-syntax": syntax("JS.sublime-syntax"),
        }
        with fake_resources(resources):
            result = inherited_syntaxes(["TS.sublime-syntax", "JSX.sublime-syntax"], FOLDER)

        self.assertEqual(
            paths(result), ["JSX.sublime-syntax", "TS.sublime-syntax", "JS.sublime-syntax"]
        )

    def test_cycles_terminate(self):
        resources = {
            "Packages/Fake/A.sublime-syntax": syntax("B.sublime-syntax"),
            "Packages/Fake/B.sublime-syntax": syntax("A.sublime-syntax"),
        }
        with fake_resources(resources):
            result = inherited_syntaxes(["A.sublime-syntax"], FOLDER)

        self.assertEqual(paths(result), ["A.sublime-syntax", "B.sublime-syntax"])

    def test_skips_missing_and_invalid_syntaxes(self):
        resources = {
            "Packages/Fake/Invalid.sublime-syntax": "contexts: [",
            "Packages/Fake/Valid.sublime-syntax": syntax(),
        }
        with fake_resources(resources):
            result = inherited_syntaxes(
                ["Missing.sublime-syntax", "Invalid.sublime-syntax", "Valid.sublime-syntax"],
                FOLDER,
            )

        self.assertEqual(paths(result), ["Valid.sublime-syntax"])

    def test_modified_syntax_is_parsed_again(self):
        path = "Packages/Fake/Base.sublime-syntax"
        for name in ("before", "after"):
            with fake_resources({path: syntax(body=f"variables:\n  {name}: x\n")}):
                ((_, result),) = inherited_syntaxes([path], "")

            self.assertEqual([item for item, _ in result.variables], [name])


class CompletionTests(DeferrableTestCase):
    BASE = syntax(body="""\
        variables:
          base_var: x
          shared_var: x
        contexts:
          main:
            - match: a
              branch_point: base_point
              branch: [one, two]
          base_context:
            - match: b
        """)
    OTHER = syntax(body="""\
        contexts:
          other_context:
            - match: c
        """)

    def setUp(self):
        self.view = sublime.active_window().new_file()
        self.view.set_scratch(True)
        self.view.assign_syntax(syntax_paths.SYNTAX_DEF)
        resources = fake_resources({
            "Packages/Fake/Base.sublime-syntax": self.BASE,
            "Packages/Fake/Other.sublime-syntax": self.OTHER,
        })
        resources.start()
        self.addCleanup(resources.stop)

    def tearDown(self):
        self.view.close()

    def complete(self, text):
        """Return completions at the `|` marker within `text`."""
        text = dedent(text)
        point = text.index("|")
        self.view.run_command("append", {"characters": text.replace("|", "")})
        completions, _ = SyntaxDefCompletionsListener(self.view).on_query_completions(
            "", [point]
        )
        return completions

    def test_contexts(self):
        completions = self.complete("""\
            %YAML 1.2
            ---
            extends: Packages/Fake/Base.sublime-syntax
            contexts:
              main:
                - include: |
              local_context:
                - match: x
            """)
        items = {item.trigger: item for item in completions}

        # overridden contexts are listed only once
        self.assertEqual(
            sorted(item.trigger for item in completions),
            ["base_context", "local_context", "main"],
        )
        self.assertEqual(items["main"].annotation, "")
        self.assertIn("goto_line", items["main"].details)
        self.assertEqual(items["base_context"].annotation, "Base")
        self.assertIn("open_file", items["base_context"].details)
        self.assertIn("Base.sublime-syntax:11", items["base_context"].details)

    def test_variables(self):
        completions = self.complete("""\
            %YAML 1.2
            ---
            extends: Packages/Fake/Base.sublime-syntax
            variables:
              shared_var: y
              local_var: y
            contexts:
              main:
                - match: '{{x|}}'
            """)

        self.assertEqual(
            sorted(item.trigger for item in completions),
            ["base_var", "local_var", "shared_var"],
        )

    def test_branch_points(self):
        completions = self.complete("""\
            %YAML 1.2
            ---
            extends: Packages/Fake/Base.sublime-syntax
            contexts:
              local_context:
                - match: x
                  fail: |
            """)

        self.assertEqual([item.trigger for item in completions], ["base_point"])

    def test_extends_flow_sequence(self):
        completions = self.complete("""\
            %YAML 1.2
            ---
            extends: [Packages/Fake/Base.sublime-syntax, Packages/Fake/Other.sublime-syntax]
            contexts:
              local_context:
                - include: |
            """)

        self.assertEqual(
            sorted(item.trigger for item in completions),
            ["base_context", "local_context", "main", "other_context"],
        )

    def test_extends_block_sequence(self):
        completions = self.complete("""\
            %YAML 1.2
            ---
            extends:
              - Packages/Fake/Base.sublime-syntax
              - Packages/Fake/Other.sublime-syntax
            contexts:
              local_context:
                - include: |
            """)

        self.assertEqual(
            sorted(item.trigger for item in completions),
            ["base_context", "local_context", "main", "other_context"],
        )

    def test_link_opens_extended_syntax(self):
        completions = self.complete("""\
            %YAML 1.2
            ---
            extends: Packages/JavaScript/TypeScript.sublime-syntax
            contexts:
              local_context:
                - include: |
            """)
        item = next(item for item in completions if item.annotation == "TypeScript")
        (href,) = re.findall(r"href='([^']*)'", item.details)
        url = html.unescape(href)
        command, _, args = url[len("subl:"):].partition(" ")

        window = sublime.active_window()
        window.run_command(command, json.loads(args))
        view = window.active_view()
        self.addCleanup(view.close)
        yield lambda: not view.is_loading() and view.sel()[0].a > 0

        line = view.substr(view.line(view.sel()[0]))
        self.assertIn(item.trigger, line)

    def test_shipped_syntax(self):
        completions = self.complete("""\
            %YAML 1.2
            ---
            extends: Packages/JavaScript/TypeScript.sublime-syntax
            contexts:
              local_context:
                - include: |
            """)
        annotations = {item.annotation for item in completions}

        # the exact chain of base syntaxes depends on the Sublime Text build
        self.assertTrue(any(a.startswith("TypeScript") for a in annotations))
        self.assertTrue(any(a.startswith("JavaScript") for a in annotations))
        self.assertIn("main", [item.trigger for item in completions])
