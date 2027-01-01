"""Tests for the render builds and the import command (carve.py, outside Sublime).

The integration cases run a real Carve 0.2 CLI when CARVE_LINT_NEW names it.
"""

import json
import os
import re
import shlex
import signal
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
    return {v["name"]: v for v in read_json("Carve.sublime-build")["variants"]}


def build_call(name, path, binary):
    """What a variant passes to Sublime's exec for the file at `path`."""
    build = read_json("Carve.sublime-build")
    options = dict(build, **build_variants()[name])
    for key in ("selector", "file_patterns", "cancel", "variants", "name"):
        options.pop(key, None)
    command = {"carve_build": carve.CarveBuildCommand}[options.pop("target")]
    window = mock.Mock()
    window.active_view.return_value.file_name.return_value = path
    window.active_view.return_value.settings.return_value = {"carve_binary": binary}
    instance = command(window)
    instance.run(**options)
    return instance.calls[0]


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
    @unittest.skipIf(os.name == "nt", "POSIX quoting")
    def test_every_build_uses_the_configured_binary(self):
        binary = ["node", "/opt/c li.js"]
        for name, args in (("Format (check only)", ["fmt", "--check"]), ("Format (write file)", ["fmt", "-w"]),
                           ("Render HTML to stdout", ["render"]), ("Render ANSI preview", ["render", "--to", "ansi"])):
            call = build_call(name, "/w/my doc.crv", binary)
            self.assertEqual(shlex.split(call["shell_cmd"]), binary + args + ["/w/my doc.crv"])
            self.assertEqual(call["working_dir"], "/w")
            self.assertEqual(call["file_regex"], carve.LINT_FILE_REGEX)
        self.assertIn("node '/opt/c li.js' render", build_call("Render HTML to file", "/w/a.crv", binary)["shell_cmd"])
        for variant in build_variants().values():
            self.assertNotIn("shell_cmd", variant)

    def test_windows_replaces_the_output_after_success(self):
        run = '"carve" "render" "C:\\100% w\\a.crv" > "C:\\100% w\\t.tmp" && '
        fail = ' || (del "C:\\100% w\\t.tmp" & exit 1)'
        for link, finish in ((False, 'move /y "C:\\100% w\\t.tmp" "C:\\100% w\\a.html" > nul'),
                             (True, 'copy /b /y "C:\\100% w\\t.tmp" "C:\\100% w\\a.html" > nul && del "C:\\100% w\\t.tmp"')):
            with mock.patch.object(carve, "temp_sibling", return_value="C:\\100% w\\t.tmp"), \
                    mock.patch.object(carve.os.path, "lexists", return_value=link), \
                    mock.patch.object(carve.os.path, "islink", return_value=link):
                cmd = carve.replace_output_command(["carve", "render", "C:\\100% w\\a.crv"], "C:\\100% w\\a.html", windows=True)
            self.assertEqual(cmd, run + finish + fail)

    def test_a_project_overrides_the_binary(self):
        view = text_view("")
        view.settings.return_value = {"carve_binary": "carve"}
        view.window.return_value.project_data.return_value = {"settings": {"carve_binary": ["node", "p.js"]}}
        self.assertEqual(carve.carve_binary(view), ["node", "p.js"])
        window = view.window.return_value
        self.assertEqual(carve.carve_binary(None, window), ["node", "p.js"])
        view.window.return_value = None
        self.assertEqual(carve.carve_binary(view), "carve")

    def test_a_build_can_be_cancelled(self):
        command = carve.CarveBuildCommand(None)
        command.run(kill=True)
        self.assertEqual(command.calls, [{"kill": True}])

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


# Documents and the ids of their headings with the row of each.
NESTED = (
    ("{$v}: r[^a]\n\nUse {{ $v }}\n\n[^a]: {#x}\n  # A", {"x": 5}),
    ("{$v}: r[^a]\n\n[^a]: {#x}\n  # A", {}),
    ("{$v}: {{ $w }}\n\n{$w}: r[^a]\n\nUse {{ $v }}\n\n[^a]: # A", {"A": 6}),
    ("{$v}: {{ $v }}\n\nUse {{ $v }}\n\n# A", {"A": 4}),
    ("> {#x}\n%% #region a\n# A", {"A": 2}),
    ("![photo][^n]\n\n[^n]: # Note", {"Note": 2}),
    ("<https://[::1]/{user}>{#A}\n\n# A", {"A": 2}),
    # Text takes the heading line below it as a lazy line.
    ("> text\n> # A\n\n# B", {"B": 3}), ("- text\n  # A\n\n  # B", {"B": 3}), ("- text\n# A\n\n# B", {"B": 3}),
    ("> - a\n>   b\n> # A\n>\n> # B", {"B": 4}), ("- ::: note\n  a\n # A\n\n# B", {"B": 4}),
    # Code and comment blocks inside containers.
    ("> ```\n> # A\n> ```\n\n# A", {"A": 4}), ("> %%%\n> # A\n> %%%\n> # A", {"A": 3}), ("> - ```js\n>   # A\n>   ```\n>   # A", {"A": 3}),
    ("> ```\n# A", {"A": 1}), ("> %%%\n> x\n%%%\n> # A", {"A": 3}), ("- a\n\n      %%%\n  # A\n  %%%\n  # A", {"A": 5}),
    ("---\n# A\n---\n# A", {"A": 3}), ("x\n\n---yaml\n# A\n---\n# A", {"A": 5}), ("x\n---yaml\n# A", {}),
    ("---\ndescription: |\n  ---\n  # sample\n---\n# Real", {"Real": 5}), ("x\n\n---yaml\n# A\n\t---\n# B\n---\n# C", {"C": 7}),
    # A list marker, a fence, a row or a break ends the text.
    ("- a\n  - # A\n- # B", {"A": 1, "B": 2}), ("> - a\n- # A", {}), ("a\n- # A\n\n- b\n  5. # B\n  1. # C", {"C": 5}),
    ("- ::: note\n  a\n  - # A\n\n  # B", {"B": 4}), ("- a\n  | b |\n  # A", {"A": 2}), ("a\n***\n# A", {"A": 2}),
    ("::: note\na\n:::\n# A", {"A": 3}), (":::: note\n::: tip\n# A\n::::\n# B", {"A": 2, "B": 4}), ("::: note\n- a\n:::\n# A", {"A": 3}),
    # Attributes belong to the next block of their own container.
    ("- {.c}\n# A\n\n# B", {"A": 1, "B": 3}), ("- {.c}\n  # A", {"A": 1}), ("::: note\n{#o}\n:::\n# A", {"A": 3}),
    ("A. # A\n\nB.  # B\n\n- [/] # C\n. . # D\n\niiii. # E", {"B": 2, "C": 4}),
    # A task box stands right behind its marker.
    ("-  [/] # A\n\n# A", {"A": 2}), ("1.  [ ] # A\n\n# A", {"A": 2}), ("A)  [ ] # A\n\n# A", {"A": 2}), ("A) [ ] # A", {"A": 0}),
    ("A.  [ ] # A", {"A": 0}), ("A.   [ ] # A\n\n# A", {"A": 2}), ("A.{.c}  [ ] # A", {"A": 0}), ("-{.c} [ ] # A", {"A": 0}),
    # An id is reserved where a block of its container takes it, also on an opener behind markers.
    ("- a\n\n  {#A}\n# A", {"A": 3}), ("text\n{#A}\nmore\n\n# A", {"A": 4}), ("> ```js {#A}\n> x\n> ```\n\n# A", {"A-2": 4}),
    ("-{#A} b\n\n# A", {"A-2": 2}), ("- ::: note {#A}\n  a\n  :::\n\n# A", {"A-2": 4}), ("> ```\n> [x]{#A}\n> ```\n\n# A", {"A": 4}),
    ("{#A}\n---yaml\nx: 1\n---\n\n# A", {"A-2": 5}),
    # A description holds blocks as an item does, a term none.
    (":: T\n: # A\n\n# A", {"A": 1, "A-2": 3}), (":: T\n: a\n: # A\n  # B", {"A": 2, "B": 3}), (":: T\n: a\n  # A\n\n  # B", {"B": 4}),
    (":: T\n: {#A}\n  # x\n\n# A", {"A": 2, "A-2": 4}), ("> :: T\n> : # A\n>     b", {"A-b": 1}), (":: T\n  # A\n: # B", {"B": 2}),
    (":: T\n: a\n- # A", {}), (":: T\n: a\n  - # A", {"A": 2}), (": # A\n\n# B", {"B": 2}),
    # The headings of a footnote come after all others, by the number of the footnote.
    ("[^1]: # A\n\n# A\n\nx[^1]", {"A": 2, "A-2": 0}), ("[^1]: a\n\n  # A\n\n# A", {"A": 4}), ("[^1]: a\n  # A\n\nx[^1]", {}),
    ("x[^y] [^x]\n\n[^x]: # A\n\n[^y]: # A\n\n  [^z]\n\n[^z]: # A\n\n# A", {"A": 10, "A-2": 4, "A-3": 2, "A-4": 8}),
    ("[^1]: {#A}\n  # B\n\n# A\n\nx[^1]", {"A": 1, "A-2": 3}), ("x[^1]\n\n- [^1]: # A", {}), ("[^1]: # A\n[^1]: # B\n\nx[^1]", {"A": 0}),
    # No id or footnote mark stands in code, in a comment or behind an escape.
    ("`[x]{#A}` b\n\n# A", {"A": 2}), ("a `b\nc [x]{#A}` d\n\n# A", {"A": 3}), ("a %% [x]{#A}\n\n# A", {"A": 2}), ("\\*{#A} b\n\n# A", {"A": 2}),
    ("``a`b``{#A} c\n\n# A", {"A-2": 2}), ("[a\nb]{#A} c\n\n# A", {"A-2": 3}), ("`[^1]` b\n\n[^1]: # A", {}),
    # Nor in a destination, a title, an attribute value or an editorial comment.
    ("[x](url \"[^a]\") [^b]\n\n[^a]: # A\n\n[^b]: # A", {"A": 4}), ("![a [^a]](u) [^b]\n\n[^a]: # A\n\n[^b]: # A", {"A": 4}),
    ("*x*{title=\"[^a]\"} [^b]\n\n[^a]: # A\n\n[^b]: # A", {"A": 4}), ("{title=\"[^a]\"} [^b]\n\n[^a]: # A\n\n[^b]: # A", {"A": 4}),
    ("[x]{title=\"foo %% bar\" #A}\n\n# A", {"A-2": 2}), ("[x](u \"a %% b\"){#A}\n\n# A", {"A-2": 2}), ("[x](u \"[y]{#A}\")\n\n# A", {"A": 2}),
    ("[l](/u) and (b){#A}\n\n# A", {"A": 2}), ("`a`{=html}{#A}\n\n# A", {"A": 2}), ("</#Q>{#A}\n\n# A", {"A": 2}),
    ("{# [x]{#A} #} b\n\n# A", {"A": 2}), ("{# a #}{#A} b\n\n# A", {"A-2": 2}),
    # A bracket that closes no pair, an unpaired run of backticks and a comment in a cell hide nothing and take nothing.
    ("x]{#A} b\n\n# A", {"A": 2}), ("x](u){#A} b\n\n# A", {"A": 2}), ("[[x]{#A} b\n\n# A", {"A-2": 2}), ("[^a](u \"[^b]\")\n\n[^b]: # A\n\n[^a]: # A", {"A-2": 2, "A": 4}),
    ("```a `b` [x]{#A}`\n\n# A", {"A-2": 2}), ("```a `[x]{#A}`\n\n# A", {"A": 2}), ("| a %% b | [x]{#A} |\n\n# A", {"A-2": 2}), ("| a %% b |{#A}\n\n# A", {"A-2": 2}),
    ("| a %% [x]{#A} | b |\n\n# A", {"A": 2}), ("<http://a.b>{#A} c\n\n# A", {"A-2": 2}), ("a >{#A} c\n\n# A", {"A": 2}), ("_x_{#A} c\n\n# A", {"A": 2}),
    ("b` [x]{#A}\n%% c\nx `c\n\n# A", {"A-2": 4}), ("b` [x]{#A}\nx `c\n\n# A", {"A": 3}), ("[x\n%% [y]{#B}\nz]{#A}\n\n# A\n\n# B", {"A-2": 4, "B": 6}),
    ("# a\n  %% c\n  b\n\n# A", {"a-b": 0, "A": 4}),
    # The id of an opener replaces the one of the line above; some openers take none.
    ("{#B}\n::: note {#A}\na\n:::\n\n# A\n\n# B", {"A-2": 5, "B": 7}), ("{#B}\n``` js {#A}\na\n```\n\n# A\n\n# B", {"A-2": 5, "B": 7}),
    ("::: | {#A}\na\n:::\n\n# A", {"A": 4}), ("```=html {#A}\na\n```\n\n# A", {"A": 4}),
    # The title of a div is text, the one of a fence an attribute. Further words end the parts of an opener.
    ("::: note \"[x]{#A}\"\n:::\n\n# A", {"A-2": 3}), ("::: note \"a\\\" [x]{#A}\" {#B}\n:::\n\n# A\n\n# B", {"A-2": 3, "B-2": 5}),
    (":::note \"[^b]\"\n:::\n\n[^a]: # A\n\n[^b]: # A", {"A": 5}), ("> ::: note \"T %% [x]{#A}\"\n\n# A", {"A": 2}),
    ("```js \"[x]{#A}\"\n```\n\n# A", {"A": 3}), ("::: note [[x]{#A}]\n:::\n\n# A", {"A": 3}), ("::: note [x]{#A}\n:::\n\n# A", {"A-2": 3}),
    ("::: note[x]{#A}\n:::\n\n# A", {"A": 3}), ("::: a b {#A}\n:::\n\n# A", {"A": 3}), ("```  js {#A}\n```\n\n# A", {"A": 3}),
    # Definitions and directives are one line each, so a heading may stand right below.
    ("[a]: /u \"t\" {.c}\n# A", {"A": 1}), ("[a]: /u\n  \"t\"\n# A", {"A": 2}), ("[a]: /u x\n# A", {}), ("- [a]: /u\n  # A", {}),
    ("*[AB]: x\n  # A\n# B", {"B": 2}), ("{$v}: 1\n# A", {"A": 1}), ("{$v}\n# A", {}), ("::youtube[x]{#A}\n# A", {"A-2": 1}),
    ("[^1]: a\n[b]: /u\n# A", {"A": 2}), ("[a]: /u {#A}\n\n# A", {"A-2": 2}),
    ("[a]: /u{#A}\n# A", {"A": 1}), ("[a]: /u{#B} {#A}\n# A\n\n# B", {"A-2": 1, "B": 3}), ("[a]: /u\n  \"t\" {#A}\n# A", {"A-2": 2}),
    ("[a]: /u\n  {#A}\n# A", {"A-2": 2}), ("{#B}\n[a]: /u \"{#A}\"\n\n# A\n\n# B", {"A": 3, "B-2": 5}),
    # A caption takes no lazy line, where its block stands right above.
    ("| a |\n^ Cap\n# A", {"A": 2}), ("> # A\n^ Cap\n  more\n# B", {"A": 0, "B": 3}), ("- > a\n  ^ Cap\n  # A", {"A": 2}),
    ("![a](b.png)\n^ Cap\n# A", {"A": 2}), ("::: figure\n![a](b.png)\n:::\n^ Cap\n# A", {"A": 4}), ("```\na\n```\n^ Cap\n# A", {"A": 4}),
    ("a\n^ Cap\n# A", {}), ("::: note\na\n:::\n^ Cap\n# A", {}), ("| a |\n\n^ Cap\n# A", {}), ("| a |\n+ b |\n# A", {"A": 2}),
    ("- | a |\n- ^ Cap\n# A", {}), ("- | a |\n- + b |\n# A", {}), ("- | a |\n  ^ Cap\n# A", {"A": 2}),
    # Attributes of a table row and of its cells.
    ("| a |{#A}\n\n# A", {"A-2": 2}), ("| a | {#A} %% c\n\n# A", {"A-2": 2}), ("|={#A} a | b |\n\n# A", {"A-2": 2}), ("| a | {#A} |\n\n# A", {"A": 2}),
    ("| `|{#A}` |\n\n# A", {"A": 2}), ("| a |{#A}{.class}\n# A", {"A-2": 1}), ("| a | {.c}{#A} %% c\n# A", {"A-2": 1}),
    # A plus attaches the block below it to the item or quote above.
    ("- a\n+\n# A\n\n# A", {"A": 2, "A-2": 4}), ("- a\n+\n# A\n  b\n- # C", {"A-b": 2, "C": 4}), ("> a\n+\n# A\n> # B", {"A": 2, "B": 3}),
    ("- +\n# A\n- b", {"A": 1}), ("- a\n+\n```\n# A\n\n# A\n```\n# B", {"B": 7}), ("- a\n+\n%% c\n# A", {"A": 3}), ("- a\n+\n  # A", {}),
    ("- a\n+\n\n# A", {"A": 3}), ("a\n+\n# A", {}), ("- # a\n+\n{#A}\n# B\n\n# A", {"a": 0, "A": 3, "A-2": 5}),
    ("- :: t\n+\n# A\n\n# A", {"A": 4}), ("> :: t\n+\n# A\n\n# A", {"A": 4}), ("- :: t\n  : d\n+\n# A\n\n# A", {"A": 5}),
    ("- :: t\n  ***\n+\n# A\n\n# A", {"A": 3, "A-2": 5}),
    ("> - +\n- # A", {"A": 1}), ("- - +\n- # A", {"A": 1}), ("- +\n- # A", {"A": 1}), ("1. +\n2. # A\n\n   # B", {"A": 1, "B": 3}),
    # A plus in an attached block is text (C2-B-242).
    ("> - +\n- +\n# A", {}), ("- +\n-a\n# A", {}), ("> - +\n> - # A", {"A": 1}),
    (":: T\n\na\n\n: # A", {}),
    ("{#B}\n::youtube[x]{#A}\n\n# A\n\n# B", {"A-2": 3, "B": 5}), ("{#A}\n{{ a.crv }}\n\n# A", {"A": 3}),
    ("> a\n+\na) x\nb) # A", {"A": 3}), ("- a\n+\n- # A\n- # B", {"A": 2, "B": 3}), ("- a\n+\n> x\n^ Cap\n# A", {"A": 4}),
    # One malformed part makes an attribute block text.
    ("{#über}\n# A\n\n# B", {"B": 3}), ("{#a.b}\n# A\n\n# B", {"B": 3}), ("{:de-CH #x}\n# A", {"x": 1}), ("{ID=x}\n# A", {"x": 1}),
    ("- \t# A\n\n  # B", {"A": 0, "B": 2}), ("- \t# A\n\tb", {"A": 0}), ("> - \t# A\n>     b\n>      # B", {"A": 0}), ("# \tA", {"A": 0}),
    ("# [x][k\n  %% b]", {"x-k": 0}),
    ("> > # A\n> >   b\n>   c", {"A-b": 0}), ("- # A\n    b\n  # B", {"A-b": 0, "B": 2}), ("text\n%% #region x\n# A", {"A": 2}),
    ("{#x}\n%% #region a\n# A", {"x": 2}), ("::: >\na\n:::\n^ Cap\n# A", {"A": 4}),
    # What a link definition has already is not taken from the next line.
    ("[p]: /u {#x}\n  {#y}\n# A", {"y": 2}), ("[p]: /u \"t\"\n  {#x}\n# A", {"A": 2}),
    ("{$v #x}: a\n# A", {}), ("{.x}\n{$v}: a\n# A", {"A": 2}), ("{#x}\n{$v}: a\n# A", {}), ("{$v .x}: a\n# A", {"A": 1}), ("::_x[a]\n# A", {"A": 1}), ("::x-[a]\n# A", {}),
    ("[x](a(b(c(d)))){#A}\n\n# A", {"A-2": 2}), ("<https://[::1]/>{#A}\n\n# A", {"A-2": 2}),
    ("| a \\|{#A} b |\n\n# A", {"A": 2}), ("| a |{#A} b |\n\n# A", {"A-2": 2}),
    # A mark in the text of an image or in an unused snippet references no footnote, and an unused one has no target.
    ("![a [^a]][p] b[^b]\n\n[p]: /u\n\n[^a]: # A\n\n[^b]: # A", {"A": 6}), ("{$v}: a[^a]\n\n[^a]: # A", {}),
    ("[^a]: {#x}\n  # A\n\n# x", {"x-2": 3}),
)


def marker_places(text):
    """Where a syntax could see the marker of a heading or an item."""
    rows = enumerate(text.split("\n"))
    return {(row, match.start()) for row, line in rows for match in re.finditer(r"[#*-]|\w\.", line)}


class HeadingIds(unittest.TestCase):
    def test_nested_containers(self):
        for text, ids in NESTED:
            places = marker_places(text)
            self.assertEqual(heading_ids(text, headings=places, items=places), ids, text)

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

    def test_headings_behind_several_markers_take_part(self):
        text = "- > # A\n\n> - > # A\n\n1. - [x] # A\n\n# A"
        ids = heading_ids(text, headings={(6, 0)}, items={(0, 0), (2, 2), (4, 0)})
        self.assertEqual(ids, {"A": 0, "A-2": 2, "A-3": 4, "A-4": 6})
        self.assertEqual(heading_ids("text\n- > # A"), {})
        self.assertEqual(heading_ids("> {#o}\n- > # A", items={(1, 0)}), {"A": 1})

    def test_a_quoted_heading_runs_on_over_deeper_lines(self):
        for text, ids in (("> = A\n>   b", {"A-b": 0}), ("> # A\n>   b\n>    c\n> d", {"A-b-c": 0}), ("> = A\n> b", {"A": 0}),
                          ("> = A\n>   ```\n>   b", {"A": 0}), ("> = A\n>\n>   b", {"A": 0}), ("> > = A\n>     b", {"A": 0}),
                          ("> = A\n  > b", {"A": 0})):
            self.assertEqual(heading_ids(text, headings={(0, text.index(text.lstrip("> ")))}), ids, text)

    def test_a_shifted_quote_keeps_its_containers_apart(self):
        for text, headings, ids in (("> - {#A}\n  > # A\n\n# A", {(1, 4), (3, 0)}, {"A": 1, "A-2": 3}),
                                    ("> - {#A}\n > # A\n\n# A", {(1, 3), (3, 0)}, {"A": 1, "A-2": 3}),
                                    ("- x\n\n  > # A\n>   b\n\n# A", {(2, 4), (5, 0)}, {"A": 2, "A-2": 5})):
            self.assertEqual(heading_ids(text, headings=headings), ids, text)

    def test_an_id_of_an_item_with_a_quote_is_reserved(self):
        for text in ("- {#A}\n  > text", "> - {#A}\n>   > text", "- {#A}\n  > {.x}\n  > text"):
            self.assertEqual(heading_ids(text + "\n\n# A"), {"A-2": text.count("\n") + 2}, text)
        self.assertEqual(heading_ids("- {#A}\n  > # B\n\n# A"), {"B": 1, "A-2": 3})
        for text in ("- {#A}\n> text", "> - {#A}\n> > text", "> - {#A}\n > > text"):
            self.assertEqual(heading_ids(text + "\n\n# A"), {"A": 3}, text)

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

    def test_an_id_counts_where_the_syntax_still_sees_a_comment(self):
        text = "- %%%\n  x\n  %%%\n\n[x]{#A} b\n\n# A"
        self.assertEqual(heading_ids(text, literal={(4, 3)}), {"A-2": 6})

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
        for between in ("", "text\n", "%%% block\n%%%"):
            self.assertEqual(heading_ids("{#ref}\n%s\n# H" % between), {"H": between.count("\n") + 2})
        for between in ("text", "%%% block"):
            self.assertEqual(heading_ids("{#ref}\n%s\n# H" % between), {}, between)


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


@unittest.skipIf(os.name == "nt", "uses POSIX shell commands")
class RenderToFile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.join(os.path.realpath(tmp.name), "it's a dir")
        os.mkdir(self.tmp)
        self.source = os.path.join(self.tmp, "a.b.crv")
        self.html = os.path.join(self.tmp, "a.b.html")

    def write(self, text):
        with open(self.html, "w", encoding="utf-8") as handle:
            handle.write(text)

    def read(self):
        with open(self.html, encoding="utf-8") as handle:
            return handle.read()

    def build(self, binary):
        call = build_call("Render HTML to file", self.source, binary)
        argv, shell = carve.shell_argv(call["shell_cmd"])
        return subprocess.run(argv, shell=shell, cwd=call["working_dir"], stderr=subprocess.DEVNULL).returncode

    def test_a_failed_render_keeps_the_old_output(self):
        self.write("old")
        self.assertEqual(self.build("/no/such/carve"), 127)
        self.assertEqual(self.build(["sh", "-c", "echo partial; exit 2"]), 2)
        self.assertEqual(self.read(), "old")
        self.assertEqual(os.listdir(self.tmp), ["a.b.html"])

    def test_success_replaces_the_output_and_keeps_its_mode(self):
        self.assertEqual(self.build(["sh", "-c", "echo new"]), 0)
        self.assertEqual(self.read(), "new\n")
        self.write("a longer old text")
        os.chmod(self.html, 0o600)
        self.assertEqual(self.build(["sh", "-c", "echo new"]), 0)
        self.assertEqual(self.read(), "new\n")
        self.assertEqual(os.stat(self.html).st_mode & 0o777, 0o600)
        self.assertEqual(os.listdir(self.tmp), ["a.b.html"])

    def test_a_plain_file_is_replaced_not_rewritten(self):
        self.write("old")
        before = os.stat(self.html).st_ino
        with open(self.html, encoding="utf-8") as handle:
            self.assertEqual(self.build(["sh", "-c", "echo new"]), 0)
            self.assertEqual(handle.read(), "old")
            self.assertNotEqual(os.stat(self.html).st_ino, before)

    def test_a_folder_at_the_output_is_refused(self):
        os.mkdir(self.html)
        with mock.patch.object(carve.sublime, "error_message", mock.Mock(), create=True) as error, \
                self.assertRaises(IndexError):
            build_call("Render HTML to file", self.source, "carve")
        self.assertIn("a.b.html, a folder has that name", error.call_args[0][0])

    def test_a_symlink_is_written_through_and_a_read_only_file_is_kept(self):
        real = os.path.join(self.tmp, "real.html")
        os.symlink("real.html", self.html)
        self.assertEqual(self.build(["sh", "-c", "echo new"]), 0)
        self.assertTrue(os.path.islink(self.html))
        with open(real, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "new\n")
        if os.geteuid() == 0:
            return
        os.chmod(real, 0o444)
        self.assertNotEqual(self.build(["sh", "-c", "echo newer"]), 0)
        self.assertEqual(self.read(), "new\n")

    def test_a_cancelled_render_leaves_no_temporary_file(self):
        self.write("old")
        call = build_call("Render HTML to file", self.source, ["sh", "-c", "echo x; sleep 30"])
        argv, shell = carve.shell_argv(call["shell_cmd"])
        proc = subprocess.Popen(argv, shell=shell, start_new_session=True)
        for _ in range(100):
            if len(os.listdir(self.tmp)) == 2:
                break
            time.sleep(0.05)
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=10)
        self.assertEqual(os.listdir(self.tmp), ["a.b.html"])
        self.assertEqual(self.read(), "old")

    def test_cancel_removes_what_a_killed_shell_left(self):
        def cancel(attempts):
            queued = []
            window = mock.Mock()
            window.active_view.return_value.file_name.return_value = self.source
            window.active_view.return_value.settings.return_value = {"carve_binary": "carve"}
            command = carve.CarveBuildCommand(window)
            command.run(args=["-t", "html"], to_file="html")
            self.assertIn(os.path.basename(command.temp), command.calls[0]["shell_cmd"])
            temp = command.temp
            with mock.patch.object(
                carve.sublime, "set_timeout_async", lambda fn, delay=0: queued.append(fn), create=True
            ):
                command.run(kill=True)
                self.assertEqual(command.calls[-1], {"kill": True})
                yield temp, queued
                for _ in range(attempts):
                    queued.pop(0)()
                self.assertEqual(queued, [])
                command.run(kill=True)
                self.assertEqual(queued, [])

        for temp, queued in cancel(1):
            with open(temp, "w"):
                pass
        self.assertEqual(os.listdir(self.tmp), [])

        # Windows refuses the removal while the process still holds the file.
        busy = [PermissionError(), FileNotFoundError(), None]
        with mock.patch.object(carve.os, "remove", side_effect=busy) as remove:
            for temp, queued in cancel(3):
                pass
        self.assertEqual(remove.call_args_list, [mock.call(temp)] * 3)

        # A finished render leaves nothing to remove, and the tries end.
        for temp, queued in cancel(21):
            pass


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
        self.assert_a_full_disk_keeps_the_old_file()

    @unittest.skipIf(os.name == "nt", "POSIX symlinks")
    def test_a_failed_write_keeps_the_target_of_a_symlink(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        real = os.path.join(folder.name, "real.crv")
        os.symlink(real, os.path.join(folder.name, "link.crv"))
        os.symlink(os.path.join(folder.name, "link.crv"), self.target)
        self.write(b"= Old\n")
        self.assert_a_full_disk_keeps_the_old_file()
        self.assertTrue(os.path.islink(self.target))
        self.assertEqual(sorted(os.listdir(folder.name)), ["link.crv", "real.crv"])

    def assert_a_full_disk_keeps_the_old_file(self):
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

    def render(self, text, *args):
        path = self.write("c.crv", text)
        out = subprocess.run(shlex.split(CLI) + ["render"] + list(args) + [path], stdout=subprocess.PIPE, check=True)
        return out.stdout.decode("utf-8")

    def completions(self):
        for item in read_json("Carve.sublime-completions")["completions"]:
            text = re.sub(r"\$\{\d:([^}]*)\}", r"\1", item["contents"])
            yield item["trigger"].split("\t") + [re.sub(r"\$\d", "Body", text)]

    def test_the_completions_named_admonition_are_admonitions(self):
        for trigger, kind, text in self.completions():
            if kind in (" admonition", " div"):
                element = "<aside" if kind == " admonition" else "<div"
                self.assertIn(element, self.render(text), trigger)

    def test_the_tabs_completion_renders_tabs(self):
        text = {trigger: text for trigger, _, text in self.completions()}["tabs"]
        self.assertIn('type="radio"', self.render(text, "--extensions", '["carve.tabs"]'))

    def write(self, name, text):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def build(self, name):
        path = self.write("doc.crv", "= Hi\n")
        call = build_call(name, path, shlex.split(CLI))
        argv, shell = carve.shell_argv(call["shell_cmd"])
        out = subprocess.run(argv, shell=shell, cwd=call["working_dir"], stdout=subprocess.PIPE, check=True)
        return out.stdout.decode("utf-8")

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

    def test_the_engine_gives_the_same_ids_in_nested_containers(self):
        for text, ids in (("- > # A\n\n> - > # A\n\n1. - [x] # A\n\n# A", ["A", "A-2", "A-3", "A-4"]),
                          ("> {#o}\n- > # A", ["A"]), ("- {#A}\n  > text\n\n# A", ["A-2"]),
                          ("> - {#A}\n>   > text\n\n# A", ["A-2"]), ("- {#A}\n> text\n\n# A", ["A"]),
                          ("> - {#A}\n > > text\n\n# A", ["A"]), ("> = A\n>   b\n\n# A", ["A-b", "A"])):
            path = self.write("n.crv", text + "\n")
            html = subprocess.run(shlex.split(CLI) + ["render", "--no-sections", path], stdout=subprocess.PIPE, check=True)
            self.assertEqual(re.findall(r'<h1 id="([^"]*)"', html.stdout.decode("utf-8")), ids, text)

    def test_the_engine_agrees_with_the_nested_cases(self):
        for text, ids in NESTED:
            html = self.render(text + "\n", "--no-sections")
            self.assertEqual(sorted(re.findall(r'<h\d id="([^"]*)"', html)), sorted(ids), text)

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
