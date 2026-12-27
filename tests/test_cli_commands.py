"""Tests for the render builds and the import command (carve.py, outside Sublime).

The integration cases run a real Carve 0.2 CLI when CARVE_LINT_NEW names it.
"""

import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_lint_include_root import ROOT, carve

CLI = os.environ.get("CARVE_LINT_NEW")


def read_json(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as handle:
        return json.loads(re.sub(r"^\s*//.*$", "", handle.read(), flags=re.M))


def build_variants():
    return {v["name"]: v.get("shell_cmd") for v in read_json("Carve.sublime-build")["variants"]}


class FakeView:
    """A view over `text` whose scopes stand at the (row, column) pairs given."""

    def __init__(self, text, headings=(), continuations=(), literal=(), items=()):
        self.text = text
        self.scopes = {
            "punctuation.definition.heading.carve": headings,
            "markup.heading.carve - punctuation.definition.heading.carve": continuations,
            "punctuation.definition.list.begin.carve": items,
        }
        self.literal = literal

    def text_point(self, row, col):
        return (row, col)

    def match_selector(self, point, selector):
        if "markup.raw" in selector:
            return point in self.literal
        return point in self.scopes[selector]

    def size(self):
        return len(self.text)

    def substr(self, region):
        return self.text


def heading_ids(text, **scopes):
    """The ids of `text`; every line that starts with a marker is a heading unless `headings` is given."""
    scopes.setdefault("headings", {(r, 0) for r, line in enumerate(text.split("\n")) if re.match("#+ ", line)})
    with mock.patch.object(carve.sublime, "Region", lambda a, b: (a, b), create=True):
        return carve.heading_ids(FakeView(text, **scopes))


class Commands(unittest.TestCase):
    def test_the_render_builds_use_the_0_2_commands(self):
        variants = build_variants()
        self.assertEqual(variants["Render HTML to stdout"], 'carve render "$file"')
        self.assertEqual(
            variants["Render HTML to file"], 'carve render "$file" > "${file_base_name}.html"'
        )
        self.assertEqual(variants["Render ANSI preview"], 'carve render --to ansi "$file"')

    def test_import_formats(self):
        for path, fmt in (("a.md", "gfm"), ("a.markdown", "gfm"), ("a.html", "html"),
                          ("a.HTM", "html"), ("a.crv", None), (None, None)):
            self.assertEqual(carve.import_format(path), fmt)

    def test_the_palette_names_carve_import(self):
        captions = {c["command"]: c["caption"] for c in read_json("Default.sublime-commands")}
        self.assertIn("(carve import)", captions["carve_import"])

    def test_crossrefs_reach_both_heading_spellings(self):
        text = "= First one\n\n{#own}\n== Second\n\n # Third\n\ntext\n= no\n"
        ids = heading_ids(text, headings={(0, 0), (3, 0), (5, 1)})
        self.assertEqual(ids, {"First-one": 0, "own": 3, "Third": 5})


# Heading source and the id the Carve 0.2.3 engines give it.
SLUGS = (
    ("1. Caf\u00e9/\u8336 \U0001f6b2", "s-1-Caf\u00e9-\u8336-\U0001f6b2"),
    ("Cafe\u0301", "Caf\u00e9"),
    ("[Read](help \"T\") [on][ref] [t *x*]", "Read-on-t-x"),
    ("![alt](i.png) `a b` $`x+1` `<b>`{=html}", "alt-a-b-x-1"),
    ("a{*b*}c {+in+} {-out-} {#note#}", "abc-in-out"),
    ("Note[^1] ^[inline] </#ref> :smile: {% gone %} %% tail", "Note"),
    ("*Bold*{.c} [span]{#x} :kbd[Ctrl]", "Bold-span-Ctrl"),
    ("Don't \u201cstop\u201d \u2013 go\u2026 (tm)", "Don-t-stop-go-tm"),
    ("a\\*b `{#no}`", "a-b-no"),
    ("zero\u200bwidth \u2122", "zerowidth-tm"),
    ("\\*", "s"),
    ("C:\\Users\\Alice", "C-Users-Alice"),
    ("\u00bd cup", "s-\u00bd-cup"),
    ("<https://x.y/z>", "https-x-y-z"),
)


class HeadingIds(unittest.TestCase):
    def test_slugs(self):
        for source, slug in SLUGS:
            self.assertEqual(heading_ids("# " + source), {slug: 0}, source)

    def test_a_heading_continues_on_the_next_line(self):
        ids = heading_ids("# [Read](help)\n  guide\n %% note\n  more\n\n  text", continuations={(1, 2), (3, 2)})
        self.assertEqual(ids, {"Read-guide-more": 0})

    def test_authored_ids_are_reserved_before_generated_ones(self):
        self.assertEqual(heading_ids("# A\n\n{#A}\n# B\n\n# B"), {"A-2": 0, "A": 3, "B": 5})
        self.assertEqual(heading_ids("{#p-2}\n# x\n\n# p\n\n# p"), {"p-2": 1, "p": 3, "p-3": 5})

    def test_ids_of_other_elements_are_reserved(self):
        self.assertEqual(heading_ids("[x]{#A} t\n\n::: note {#B}\n:::\n\n# A\n# B"), {"A-2": 5, "B-2": 6})
        self.assertEqual(heading_ids("no {#A} id\n\n`[x]{#A}`\n\n# A", literal={(2, 4)}), {"A": 4})

    def test_headings_in_quotes_and_items_take_part(self):
        ids = heading_ids("> # A\n\n- # A\n\n# A", headings={(0, 2), (4, 0)}, items={(2, 0)})
        self.assertEqual(ids, {"A": 0, "A-2": 2, "A-3": 4})
        self.assertEqual(heading_ids("text\n- # A", items=()), {})

    def test_the_attribute_block_is_read_item_by_item(self):
        for block, own in (('{#a title="Issue #7"}', "a"), ("{title='#x' .c #q}", "q"), ("{#a #b}", "b"),
                           ("{#a}{.b}", "a"), ('{title="a } b" #a}', "a"), ("{title=#x}", "H"), ("  { #a }  ", "a")):
            self.assertEqual(heading_ids(block + "\n# H"), {own: 1}, block)

    def test_only_attached_blocks_are_reserved(self):
        for text in ("word{#A} b", "{#A}\n", "{#A}{#B}\nText", "{#A}\n%% c\n{.x}\n", "{#A}\n{#B}\nText"):
            self.assertIn("A", heading_ids(text + "\n\n# A"), text)
        self.assertEqual(heading_ids("{id=foo}\n# T\n\n{.c id=\"a b\"}\n# U\n\n# foo"), {"foo": 1, "a b": 4, "foo-2": 6})

    def test_blocks_behind_braced_markup_and_openers(self):
        self.assertEqual(heading_ids("{*b*}{#A}\n\n# A"), {"A-2": 2})
        self.assertEqual(heading_ids('::: note "Using {id=B}" {#C}\nt\n:::\n\n# B'), {"B": 4})
        self.assertEqual(heading_ids("{id=X id=foo.bar}\n# T"), {"foo.bar": 1})

    def test_an_underscore_starts_a_key_or_emphasis(self):
        self.assertEqual(heading_ids("{_key=1 #A}\n# H"), {"A": 1})
        self.assertEqual(heading_ids("# [test]{_key=1}"), {"test": 0})
        self.assertEqual(heading_ids("{_a_}{#A}\n\n# A"), {"A-2": 2})

    def test_inline_ids_in_terms_and_links_are_reserved(self):
        for line in (":: [text]{#A} term", ":: *b*{#A} term", "[l](u){#A} x"):
            self.assertEqual(heading_ids(line + "\n\n# A"), {"A-2": 2}, line)
        for line in ("``` js [x]{#A} y\n```", '::: note "T" [*t*{#A}]\n:::', '::: note "V (b){#A}"\n:::', "\n(b){#A} x"):
            self.assertEqual(heading_ids(line + "\n\n# A"), {"A": 3}, line)

    def test_attributes_in_an_item_stay_in_it(self):
        for text, own in (("- {#A}\n# B", "B"), ("- {#A}\n # B", "A"), ("- {#A}\n  {.x}\n  # B", "A"),
                          ("- {#A}\n{#C}\n# B", "C"), ("{#C}\n- {.x}\n  # B", "B"), ("> - {#A}\n> # B", "B"),
                          ("> - {#A}\n>   # B", "A"), ("- [ ] {#A}\n  # B", "A")):
            row = text.count("\n")
            headings = {(row, len(text.split("\n")[row]) - 3)}
            self.assertEqual(heading_ids(text, headings=headings), {own: row}, text)

    def test_a_task_box_needs_its_item(self):
        self.assertEqual(heading_ids("[x] {#A}\ntext\n\n# A"), {"A": 3})
        self.assertEqual(heading_ids("- [>] {#A}\n> # B", headings={(1, 2)}), {"B": 1})
        self.assertEqual(heading_ids("- [>] {#A}\n  # B", headings={(1, 2)}), {"A": 1})

    def test_long_marker_lines_stay_fast(self):
        text = "\n".join(marker * 3000 + "text {#a} # x" for marker in ("-  ", "i. ", "> ", "1)   ", "- [ ] "))
        text += "\n> ::: " + "{#X} " * 80000 + "\n-" + " " * 80000 + "x"
        text += "\n" + "1" * 16000 + ". > {.x}\n" + "i" * 16000 + ". > {#a}\nx"
        start = time.time()
        heading_ids(text)
        self.assertLess(time.time() - start, 5)

    def test_attributes_above_a_container_stay_with_it(self):
        self.assertEqual(heading_ids("{#o}\n> # A", headings={(1, 2)}), {"A": 1})
        self.assertEqual(heading_ids("> {#o}\n> # A", headings={(1, 2)}), {"o": 1})
        self.assertEqual(heading_ids("{#o}\n- # A", items={(1, 0)}), {"A": 1})
        self.assertEqual(heading_ids("- {#o}\n  # A", headings={(1, 2)}), {"o": 1})

    def test_an_id_outside_its_item_is_not_reserved(self):
        for text in ("- {#A}", "- {#A}\ntext\n", "- {#A}\n%% c", "- {#A}\n  {.x}",
                     "> {#A}", "> {#A}\n{.x}", "- {#A}\n> text\n"):
            row = text.count("\n") + 1
            self.assertEqual(heading_ids(text + "\n# A"), {"A": row}, text)
        self.assertEqual(heading_ids("- {#A}\n  text\n\n# A"), {"A-2": 3})

    def test_task_and_letter_items_hold_headings(self):
        for item in ("- [x] ", "- [?] ", "a) ", "iv. "):
            self.assertEqual(heading_ids(item + "# A\n\n# A", items={(0, 0)}), {"A": 0, "A-2": 2}, item)

    def test_a_carve_example_holds_no_headings(self):
        text = "# A\n\n```crv\n# A\n```\n\n# A"
        self.assertEqual(heading_ids(text, literal={(3, 0)}), {"A": 0, "A-2": 6})

    def test_a_link_wraps_in_a_heading(self):
        ids = heading_ids("# See [the\n  manual](https://x.org) %% c\n  now", continuations={(1, 2), (2, 2)})
        self.assertEqual(ids, {"See-the-manual-now": 0})

    def test_an_id_reaches_its_heading_past_comments_and_attributes(self):
        self.assertEqual(heading_ids("{#ref}\n%% comment\n{.c}\n# H"), {"ref": 3})
        for between in ("", "text", "%%% block"):
            self.assertEqual(heading_ids("{#ref}\n%s\n# H" % between), {"H": 2})


class Region:
    def __init__(self, a, b=None):
        self.a, self.b = a, a if b is None else b

    def begin(self):
        return self.a


class LineView(FakeView):
    """A one-line view with the caret at `caret`; `literal` holds plain offsets."""

    def __init__(self, text, caret, literal=()):
        super().__init__(text, literal=literal)
        self.caret = caret

    def sel(self):
        return [Region(self.caret)]

    def line(self, point):
        return Region(0, len(self.text))


class CrossrefUnderCursor(unittest.TestCase):
    def target(self, text, caret, literal=()):
        command = carve.CarveGotoCrossrefCommand()
        command.view = LineView(text, caret, literal)
        return command.crossref_under_cursor()

    def test_the_reference_behind_the_caret_wins(self):
        text = "</#One></#Two> x"
        self.assertEqual([self.target(text, n) for n in (0, 6, 7, 13, 14, 15)],
                         ["One", "One", "Two", "Two", "Two", None])

    def test_a_reference_in_code_is_no_reference(self):
        self.assertIsNone(self.target("`</#One>`", 3, literal={1}))

    def test_the_target_is_compared_in_nfc(self):
        command = carve.CarveGotoCrossrefCommand()
        command.view = mock.Mock()
        with mock.patch.object(command, "crossref_under_cursor", return_value="Cafe\u0301"), \
                mock.patch.object(carve, "heading_ids", return_value={"Caf\u00e9": 4}), \
                mock.patch.object(carve, "sublime", mock.Mock()):
            command.run(None)
        command.view.text_point.assert_called_with(4, 0)


def fake_sublime(binary="carve"):
    """The sublime module with `carve_binary` set in the package settings."""
    sublime = mock.Mock()
    sublime.load_settings.return_value = {"carve_binary": binary}
    sublime.set_timeout_async.side_effect = lambda fn, delay=0: fn()
    return sublime


def text_view(text):
    view = mock.Mock()
    view.settings.return_value = {}
    view.file_name.return_value = None
    view.substr.return_value = text
    view.size.return_value = len(text)
    return view


class EmptyBinary(unittest.TestCase):
    VALUES = ([], "", " ", [""], [3], 3)

    def test_format_runs_nothing_and_keeps_the_buffer(self):
        for value in self.VALUES:
            sublime = fake_sublime(value)
            command = carve.CarveFormatCommand()
            command.view = text_view("```\na\nb\n```\n")
            with mock.patch.object(carve, "sublime", sublime), \
                    mock.patch.object(carve.subprocess, "Popen") as popen:
                command.run(None)
            popen.assert_not_called()
            command.view.replace.assert_not_called()
            self.assertIn('"carve_binary" is empty', sublime.error_message.call_args[0][0])

    def test_import_and_lint_run_nothing(self):
        sublime = fake_sublime([])
        with mock.patch.object(carve, "sublime", sublime), \
                mock.patch.object(carve.subprocess, "Popen") as popen:
            importer = carve.CarveImportCommand()
            importer.window = mock.Mock()
            importer.window.active_view.return_value = None
            importer.run(["/no/such/a.md"])
            window = mock.Mock()
            window.active_view.return_value = text_view("")
            window.active_view.return_value.file_name.return_value = "/w/a.crv"
            lint = carve.CarveLintCommand(window)
            lint.run()
        popen.assert_not_called()
        self.assertEqual(lint.calls, [])
        self.assertEqual(sublime.error_message.call_count, 2)


class ImportWrites(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.target = os.path.join(self.tmp, "a.crv")

    def convert(self, out=b"= New\n", err=b""):
        self.sublime = fake_sublime()
        command = carve.CarveImportCommand()
        command.window = mock.Mock()
        process = mock.Mock(returncode=0)
        process.communicate.return_value = (out, err)
        with mock.patch.object(carve, "sublime", self.sublime), \
                mock.patch.object(carve.subprocess, "Popen", return_value=process):
            command.convert(["carve"], "html", os.path.join(self.tmp, "a.html"), self.target)
        return command.window

    def read(self):
        with open(self.target, "rb") as handle:
            return handle.read()

    def write(self, data):
        with open(self.target, "wb") as handle:
            handle.write(data)

    def test_a_failed_write_keeps_the_old_file_and_is_reported(self):
        self.write(b"= Old\n")
        real = open

        def full_disk(path, mode="r", *args, **kwargs):
            handle = real(path, mode, *args, **kwargs)
            if "w" not in mode:
                return handle
            full = mock.MagicMock()
            full.__enter__.return_value.write.side_effect = OSError(28, "No space left on device")
            full.__exit__.side_effect = lambda *exc: handle.close()
            return full

        with mock.patch("builtins.open", full_disk):
            self.convert()
        self.assertEqual(self.read(), b"= Old\n")
        self.assertEqual(os.listdir(self.tmp), ["a.crv"])
        message = self.sublime.error_message.call_args[0][0]
        self.assertIn("could not write a.crv", message)
        self.assertIn("No space left on device", message)

    @unittest.skipIf(os.name == "nt", "POSIX modes and symlinks")
    def test_replacing_keeps_the_mode_and_a_symlink(self):
        real = os.path.join(self.tmp, "real.crv")
        with open(real, "wb") as handle:
            handle.write(b"= Old\n")
        os.chmod(real, 0o640)
        os.symlink(real, self.target)
        self.convert()
        self.assertTrue(os.path.islink(self.target))
        self.assertEqual(self.read(), b"= New\n")
        self.assertEqual(os.stat(real).st_mode & 0o777, 0o640)

    @unittest.skipIf(os.name == "nt", "POSIX symlinks")
    def test_a_dangling_symlink_never_reaches_another_file(self):
        other = os.path.join(self.tmp, "b.crv")
        with open(other, "wb") as handle:
            handle.write(b"= Other\n")
        os.symlink(os.path.join("missing", "..", "b.crv"), self.target)
        self.convert()
        with open(other, "rb") as handle:
            self.assertEqual(handle.read(), b"= Other\n")
        self.assertIn("could not write a.crv", self.sublime.error_message.call_args[0][0])

    @unittest.skipIf(os.name != "nt" and os.geteuid() == 0, "root writes read-only files")
    def test_a_read_only_file_is_kept(self):
        self.write(b"= Old\n")
        os.chmod(self.target, 0o444)
        self.convert()
        self.assertEqual(self.read(), b"= Old\n")
        self.assertEqual(os.listdir(self.tmp), ["a.crv"])
        self.assertIn("could not write a.crv", self.sublime.error_message.call_args[0][0])
        os.chmod(self.target, 0o644)

    @unittest.skipIf(os.name == "nt", "POSIX modes")
    def test_a_write_only_file_is_replaced(self):
        self.write(b"= Old\n")
        os.chmod(self.target, 0o200)
        self.convert()
        self.assertEqual(os.stat(self.target).st_mode & 0o777, 0o200)
        os.chmod(self.target, 0o600)
        self.assertEqual(self.read(), b"= New\n")

    def test_messages_of_a_successful_import_are_shown(self):
        window = self.convert(err=b"a.html:1:14: warning import-element-dropped Raw content dropped\n")
        panel = window.create_output_panel.return_value
        text = panel.run_command.call_args[0][1]["characters"]
        self.assertIn("import-element-dropped", text)
        window.run_command.assert_called_with("show_panel", {"panel": "output.carve_import"})

    def test_a_clean_import_opens_no_panel(self):
        self.convert().create_output_panel.assert_not_called()


@unittest.skipUnless(CLI, "CARVE_LINT_NEW not set")
class WithCli(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def write(self, name, text):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def build(self, name):
        path = self.write("doc.crv", "= Hi\n")
        cmd = build_variants()[name].replace("${file_base_name}", "doc").replace("$file", path)
        cmd = re.sub(r"^carve\b", lambda _: CLI, cmd)
        return subprocess.run(cmd, shell=True, cwd=self.tmp, stdout=subprocess.PIPE, check=True).stdout.decode("utf-8")

    def test_render_builds(self):
        self.assertIn("<h1>Hi</h1>", self.build("Render HTML to stdout"))
        self.assertIn("\x1b[", self.build("Render ANSI preview"))
        self.build("Render HTML to file")
        with open(os.path.join(self.tmp, "doc.html"), encoding="utf-8") as handle:
            self.assertIn("<h1>Hi</h1>", handle.read())

    def test_the_engine_gives_the_same_heading_ids(self):
        for source, slug in SLUGS:
            path = self.write("h.crv", "# %s\n\n[ref]: /u\n\n[^1]: n\n" % source)
            html = subprocess.run(shlex.split(CLI) + ["render", path], stdout=subprocess.PIPE, check=True)
            self.assertIn('id="%s"' % slug, html.stdout.decode("utf-8"))

    def test_import_writes_the_converted_file(self):
        sublime = mock.Mock()
        with mock.patch.object(carve, "sublime", sublime):
            for name, text in (("a.md", "# Hi\n\n**b**\n"), ("b.html", "<h1>Hi</h1><p><b>b</b></p>")):
                source = self.write(name, text)
                target = os.path.splitext(source)[0] + ".crv"
                command = carve.CarveImportCommand()
                command.window = mock.Mock()
                command.convert(shlex.split(CLI), carve.import_format(source), source, target)
                sublime.error_message.assert_not_called()
                with open(target, encoding="utf-8") as handle:
                    self.assertEqual(handle.read(), "= Hi\n\n*b*\n")
                command.window.create_output_panel.assert_not_called()

    def test_import_shows_dropped_content(self):
        source = self.write("a.html", '<h1>T</h1><iframe src="x.html">c</iframe><p>After</p>')
        command = carve.CarveImportCommand()
        command.window = mock.Mock()
        with mock.patch.object(carve, "sublime", mock.Mock()):
            command.convert(shlex.split(CLI), "html", source, os.path.join(self.tmp, "a.crv"))
        panel = command.window.create_output_panel.return_value
        self.assertIn("import-element-dropped", panel.run_command.call_args[0][1]["characters"])


if __name__ == "__main__":
    unittest.main()
