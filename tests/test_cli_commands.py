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
    """A view whose heading markers stand at the (row, column) pairs given."""

    def __init__(self, text, headings):
        self.text = text
        self.headings = headings

    def text_point(self, row, col):
        return (row, col)

    def match_selector(self, point, selector):
        assert selector == "punctuation.definition.heading.carve"
        return point in self.headings

    def size(self):
        return len(self.text)

    def substr(self, region):
        return self.text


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
        view = FakeView(text, {(0, 0), (3, 0), (5, 1)})
        with mock.patch.object(carve.sublime, "Region", lambda a, b: (a, b), create=True):
            ids = carve.heading_ids(view)
        self.assertEqual(ids, {"First-one": 0, "own": 3, "Second": 3, "Third": 5})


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
