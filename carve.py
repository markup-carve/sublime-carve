"""Sublime Text commands for Carve documents.

Two things Carve's own constructs make possible and that plain highlighting
cannot do:

* Cross-references are first-class in Carve (`</#id>` fills its link text from
  the target heading), so they should be navigable like code symbols.
* `carve fmt` is a canonical formatter whose output is byte-identical across
  the three engines, so formatting a buffer is safe and deterministic.

All commands are opt-in; nothing here runs on its own.
"""

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import unicodedata
import uuid

import sublime
import sublime_plugin
from Default.exec import ExecCommand

SETTINGS_FILE = "Carve.sublime-settings"

QUOTED = r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'"
ATTR_NAME = "[-0-9A-Za-z_]"
ATTR_PART = (
    r"(?:[.#]" + ATTR_NAME + "+|:(?:[0-9A-Za-z]+(?:-[0-9A-Za-z]+)*)?|[A-Za-z]" + ATTR_NAME + "*(?!=)"
    r"|[A-Za-z_]" + ATTR_NAME + r"*=(?:" + QUOTED + r"|[^\s\"'\\|}]+))"
)
# One malformed part makes the whole block text (C2-I-028 to C2-I-034).
ATTR_BLOCK = r"\{[ \n]*%s(?:[ \n]+%s)*[ \n]*\}" % (ATTR_PART, ATTR_PART)
# Behind an inline element, or at the end of the opener of a fence or div.
ATTR_RUN_RE = re.compile(r"(?:" + ATTR_BLOCK + r")+")
ATTR_ID_RE = re.compile(
    r"(?<=[{ ])(?:#([-0-9A-Za-z_]+)|[Ii][Dd]=(?:([^\s\"'{}]+)|\"([^\"\\]+)\"|'([^'\\]+)'))(?=[ }])|" + QUOTED
)
# What a line opens or continues, read behind the markers of its containers.
INDENT_RE = re.compile(r" *")
LEADING_RE = re.compile(r"(?:[ \t]|> )*")
QUOTE_RE = re.compile(r">(?: |$)")
ROMAN = r"m{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})"
# An uppercase letter with a dot takes two spaces, so that an initial is text.
ITEM_RE = re.compile(
    r"(?:[-*]|(?P<value>[0-9]{1,9}|[A-Za-z]|(?=[ivxlcdm]{2,9}[.)])" + ROMAN
    + r"|(?=[IVXLCDM]{2,9}[.)])" + ROMAN.upper() + r")(?:\)|(?<![A-Z])\.|(?P<upper>\.)(?=  |\{[^ ].*\}  ))|\.(?! +\. ))"
    r"(?P<attrs>(?:" + ATTR_BLOCK + r")*) (?:(?(upper) )\[[ xX_/!>?-]\] )?[ \t]*(?=\S)"
)
TERM_RE = re.compile(r"::? +(?=\S)")
NOTE_RE = re.compile(r"\[\^((?:\\.|[^\[\]\\])+)\]: +(?=\S)")
# One-line blocks, the first kinds only at column 0 outside of every container (C2-B-081).
LINK_DEFINITION_RE = re.compile(
    r"\[(?!\^)(?:\\.|[^\[\]\\])+\]: +\S+(?P<tail> (?:%s))?(?P<attrs> %s)?$" % (QUOTED, ATTR_BLOCK)
)
LINK_TAIL_RE = re.compile(r"(?:(?:%s)(?: (?=\{)|$))?(?P<attrs>%s)?$" % (QUOTED, ATTR_BLOCK))
ABBREVIATION_RE = re.compile(r"\*\[[0-9A-Za-z]+\]: +\S")
SNIPPET_RE = re.compile(
    r"\{\$(?P<name>[0-9A-Za-z_][-0-9A-Za-z_]*)(?: +(?!#|[Ii][Dd]=)%s)* *\}(?:%s)*: +(?P<value>\S.*)" % (ATTR_PART, ATTR_BLOCK)
)
NAME = "(?:[A-Za-z](?:[-0-9A-Za-z_]*[0-9A-Za-z])?|_[-0-9A-Za-z_]*[0-9A-Za-z])"
DIRECTIVE_RE = re.compile(r"\{\{ .*\}\}$|::" + NAME + r"\[.*\](?P<attrs>(?:" + ATTR_BLOCK + r")*)$")
MARK_OR_USE_RE = re.compile(r"\{\{ +[$]([0-9A-Za-z_][-0-9A-Za-z_]*) +\}\}|\[\^((?:\\.|[^\[\]\\])+)\]")
HEADING_RE = re.compile(r"(?:#{1,6}|={1,6}) [ \t]*(?=\S)")
ATTR_LINE_RE = re.compile(r"(?:" + ATTR_BLOCK + r")+$")
# A line at column 0 that starts with a word and with no list marker.
PLAIN_RE = re.compile(r"[A-Za-z]\w*(?![\w.)])")
COMMENT_RE = re.compile(r"%%(?!%)")
# A marker of an include region ends a block like a blank line (C2-B-137).
REGION_RE = re.compile(r"%%[ \t]*#(?:region[ \t]+[A-Za-z_][\w-]*|endregion(?:[ \t]+[A-Za-z_][\w-]*)?)$", re.ASCII)
CODE_RE = re.compile(r"(`{3,})[^`]*$")
# An opener that takes no attributes (C2-B-122).
RAW_OR_VERSE_RE = re.compile(r"`{3,} ?=|:{3,} +[|\\>]")
DIV_RE = re.compile(r"(:{3,})(?:$| |[-0-9A-Za-z_])")
# What an opener holds behind its run; anything else ends its parts (C2-B-117, C2-B-119, C2-B-254).
OPENER_RE = re.compile(
    r"(?:`{3,}(?!  ) ?[-#+./0-9A-Za-z_]*|:{3,} *" + ATTR_NAME + r"*)(?: *(?<=[ `])\"(?P<title>(?:\\.|[^\"\\])*)\")?"
    r"(?: *(?<=[ `])\[[^\]]*\])?(?: *(?P<attrs>(?:" + ATTR_BLOCK + r")+)$)?"
)
ROW_RE = re.compile(r"\|.*\| ?(?:" + ATTR_BLOCK + r")*(?:\s+%%.*)?$")
# A pipe between two cells, or what hides one.
CELL_RE = re.compile(r"\\.|(`+)(?!`).*?(?<!`)\1(?!`)|\|")
CAPTION_RE = re.compile(r"\^ +\S")
# A figure and a quote between colons take a caption.
FIGURE_RE = re.compile(r":{3,} *(?:figure|(?<= )>) *(?:\{.*)?$")
# An image or display math alone on its line.
FIGURE_LINE_RE = re.compile(r"(?:!\[.*\](?:\(.*\)|\[.*\])|\$\$(`+)[^`].*\1)(?:" + ATTR_BLOCK + r")*$")
BREAK_RE = re.compile(r"\*{3,}$")
FRONTMATTER_RE = re.compile(r"---(?P<format> ?[0-9A-Za-z]+)?$")
# The engine reads deeper markers as text (C2-B-190), at half of this for items: a list counts as well.
MAX_DEPTH = 200
INLINE_START_RE = re.compile(r"[\\`\[{}%:<]")
CROSSREF_RE = re.compile(r"</#([^>\s]+)>")
LITERAL_SCOPES = "markup.raw, markup.other.math, comment, meta.frontmatter"

LABEL = r"(?:\\.|[^\[\]\\]|\[(?:\\.|[^\[\]\\])*\])*"
PARENTHESES = r"\([^\s()]*\)"
for _ in range(6):
    PARENTHESES = r"\((?:[^\s()\\]|\\[()\\]?|%s)*\)" % PARENTHESES
URL_CHARACTER = r"[-0-9A-Za-z._~:/?#\[\]@!$&'()*+,;=%]|[^\x00-\x9f\s]"
LINK_TAIL = r"\((?:[^\s()\\]|\\[()\\]?|%s)*(?: (?:%s) *)?\)" % (PARENTHESES, QUOTED)
# What holds no id and no footnote mark of its own, each with the attributes behind it (C2-I-043).
# No element takes those behind an escape, a comment or a cross-reference.
HIDDEN_RE = re.compile(
    # The first character of every form, which passes over prose quickly.
    r"(?=[\\{<%`!\[\](])(?:" + "|".join((
        r"(?:\\[ -/:-@\[-`{-~]|\{%%(?:(?!\{%%)[\s\S])*?%%\}|</#[^>\s]+>)(?:%(run)s)?|(?<!\S)%%%%.*",
        r"(?P<block>%(run)s)",
        r"(?:(?P<mark>\[\^(?:\\.|[^\[\]\\])+\])|(?P<code>`+)(?!`)(?:(?!\n%%%%)[\s\S])*?(?<!`)(?P=code)(?!`)(?P<raw>\{=[\w-]+\})?"
        r"|\{#(?:(?!\{#(?!%(name)s+\}))[\s\S])+?#\}|<(?:[A-Za-z][-+.0-9A-Za-z]*:(?:%(url)s)+|[^\s<>\[\]]*@[^\s<>\[\]]*)>"
        r"|!\[%(label)s\](?:%(tail)s|\[(?!\^)[^\[\]]*\])|(?P<tail>(?<=\])%(tail)s))"
        r"(?P<attrs>%(run)s)?",
        r"(?P<plain>[\[\]]|`+)",
    )) % {"run": "(?:%s)+" % ATTR_BLOCK, "name": ATTR_NAME, "label": LABEL, "tail": LINK_TAIL, "url": URL_CHARACTER} + ")"
)
# Inline forms whose heading text differs from their source; the rest differs
# only in punctuation, which a slug drops.
INLINE_RE = re.compile(
    "|".join((
        r"(?:\$\$?|!)?(?P<run>`+)(?!`)(?P<code>.*?)(?<!`)(?P=run)(?!`)(?P<raw>\{=[\w-]+\})?",
        r"\\(?P<escaped>[ -/:-@\[-`{-~])",
        r"\{%.*?%\}|(?<!\S)%%.*|\{#.*?#\}",
        r"</#[^>\s]+>|\[\^[^\[\]]+\]|\^\[" + LABEL + r"\]",
        r"(?<![\w:]):index\[[^\]]*\]|(?<!\w):[A-Za-z0-9+-][\w+-]*:",
        r"\{(?=[*/_~=^,+-]\S)[*/_~=^,+-]|(?<=\S)[*/_~=^,+-]\}",
        r"(?:!|(?<![\w:]):[A-Za-z_][\w-]*)?\[(?P<label>" + LABEL + r")\]"
        r"(?:\((?:\\.|[^()\\]|\([^()]*\))*\)|\[[^\[\]]*\])?(?:" + ATTR_BLOCK + r")*",
        r"(?<=[*/_~`>}])" + ATTR_BLOCK,
    ))
)

# The characters a slug drops, and the glyphs it reads as ASCII punctuation.
SLUG_REMOVED_RE = re.compile("[\u00ad\u200b-\u200d\u202a-\u202e\u2060\u2066-\u2069\ufeff]")
SLUG_PUNCTUATION_RE = re.compile(
    "[\\x00-/:-@\\[-`{-\x7f«±»–—‘’‚“”„‟…←→↔⇐⇒⇔≠≤≥]+"
)

IMPORT_FORMATS = {
    ".md": "gfm",
    ".markdown": "gfm",
    ".html": "html",
    ".htm": "html",
}


def setting(view, key, default):
    """Read a setting, letting a view or project override the package default.

    Sublime merges project settings into view settings, so checking the view
    first is what lets a project pin its own carve build (a repo checkout, a
    pinned version) without changing the user's global preference.
    """
    if view is not None:
        value = view.settings().get(key)
        if value is not None:
            return value
    return sublime.load_settings(SETTINGS_FILE).get(key, default)


def project_setting(window, view, key, default):
    """A setting from the project, else the view, else the package.

    Carve.sublime-settings is syntax-specific and Sublime applies it after the
    project, so its default would mask a project value read via the view.
    """
    project_data = getattr(window, "project_data", None)
    data = project_data() if project_data is not None else None
    settings = data.get("settings") if isinstance(data, dict) else None
    if isinstance(settings, dict) and settings.get(key) is not None:
        return settings[key]
    return setting(view, key, default)


def lint_rules_setting(window, view):
    """The carve_lint_rules map."""
    return project_setting(window, view, "carve_lint_rules", {})


def carve_binary(view=None, window=None):
    """The `carve` executable."""
    return project_setting(window or (view.window() if view else None), view, "carve_binary", "carve")


def carve_command(binary):
    """`carve_binary` as an argv prefix; a list allows e.g. ["node", ".../cli.js"]."""
    return list(binary) if isinstance(binary, list) else [binary]


def configured_command(view=None, window=None):
    """The argv prefix from `carve_binary`, or None after reporting an unusable value.

    An empty value would run the subcommand itself, such as the system `fmt`.
    """
    command = carve_command(carve_binary(view, window))
    if command and all(isinstance(part, str) for part in command) and command[0].strip():
        return command
    sublime.error_message(
        "Carve: \"carve_binary\" is empty or invalid.\n\n"
        "Set it to the carve executable, such as \"carve\", or to a command list "
        "such as [\"node\", \"/path/to/cli.js\"]."
    )
    return None


def temp_sibling(path):
    """A new file name in the directory of `path`, for output that replaces it."""
    return os.path.join(os.path.dirname(path), ".carve-%s.tmp" % uuid.uuid4().hex)


def write_atomically(path, data):
    """Replace `path` with `data` in one step, so a failed write keeps the old file."""
    if os.path.islink(path):
        real = os.path.realpath(path)
        # Replacing would swap the link itself for a file. Python 3.3 does not resolve it on Windows.
        if os.path.islink(real) or not os.path.isfile(path):
            with open(path, "wb") as handle:
                handle.write(data)
            return
        path = real
    if os.path.exists(path):
        # A replacement needs no write access to the old file, so ask for it here.
        os.close(os.open(path, os.O_WRONLY))
    temp = temp_sibling(path)
    try:
        with open(temp, "wb") as handle:
            handle.write(data)
        if os.path.exists(path):
            shutil.copymode(path, temp)
        os.replace(temp, path)
    except OSError:
        try:
            os.remove(temp)
        except OSError:
            pass
        raise


def plain_text(text):
    """The text a heading's inline source renders, as far as its slug can tell."""

    def replace(match):
        if match.group("run"):
            return "" if match.group("raw") else match.group("code")
        if match.group("escaped"):
            return "\u00a0" if match.group("escaped") == " " else match.group("escaped")
        return plain_text(match.group("label") or "")

    return INLINE_RE.sub(replace, text) if INLINE_START_RE.search(text) else text


def slugify(text):
    """The id Carve generates for a heading with this plain text."""
    text = SLUG_REMOVED_RE.sub("", unicodedata.normalize("NFC", text)).replace("™", "(tm)")
    slug = SLUG_PUNCTUATION_RE.sub("-", text).strip("-")
    if not slug or unicodedata.category(slug[0]).startswith("N"):
        return ("s-" + slug).rstrip("-")
    return slug


def block_id(blocks):
    """The id a run of `{...}` blocks sets: the last one wins."""
    ids = [match.group(match.lastindex) for match in ATTR_ID_RE.finditer(blocks) if match.lastindex]
    return ids[-1] if ids else None


TAILS = ("link", "title")


class Container:
    """An open quote (">"), div (":"), or body of an item ("-") or of a description or footnote ("=") with its marker column."""

    def __init__(self, kind, column=-1, size=0):
        self.kind, self.column, self.size = kind, column, size
        # The column of the description list that is open directly inside.
        self.terms = None
        self.figure = False
        # The character of a bullet, or "1" for every ordered marker.
        self.sign = None


class Note(Container):
    """The body of a footnote definition at column 0, with its key."""

    def __init__(self, key):
        super().__init__("=", 0)
        self.key = key


class Snippet:
    """Stands for the footnote key of a snippet value, whose marks count where the snippet is used."""

    def __init__(self, name):
        self.name = name


class Heading:
    def __init__(self, row, text, own_id, note):
        self.row, self.parts, self.own_id, self.note = row, [text], own_id, note


class BlockReader:
    """Finds the headings and the block ids of a document by the block rules of Carve 0.2.

    A line is read from the open containers and the block above it alone (C2-B-001).
    Columns count from the innermost quote mark that the line carries (C2-B-003).
    """

    def __init__(self, lines):
        self.headings = []
        self.ids = set()
        # The lines of each text with the key of the footnote around it.
        self.texts = []
        self.notes = set()
        self.stack = [Container("")]
        # What the next line may continue: "text", a Heading, "term", a link definition without attributes ("link") or
        # with a title only ("title"), or "fence", a body that is not read.
        self.open = None
        self.column = self.fence = None
        # The id of the attribute lines directly above, "" if they set none.
        self.pending = None
        # Whether nothing or a blank line stands directly above.
        self.blank = True
        # The depth of the block directly above if it takes a caption, and whether it is a table row.
        self.host = self.closed = None
        # What a plus puts before the lines it attaches, and whether the attached block has started.
        self.prefix, self.attached = None, False
        self.lines = lines
        for row, line in enumerate(lines):
            if self.open != "fence" and len(self.stack) == 1:
                # Most lines of prose need none of the tests in `read`.
                if not line:
                    self.open, self.pending, self.blank, self.closed = None, None, True, None
                    continue
                if PLAIN_RE.match(line):
                    self.reserve(self.pending)
                    if self.open == "text":
                        self.texts[-1][1].append(line)
                    else:
                        self.texts.append((None, [line]))
                        self.stack[0].terms = None
                    self.open, self.pending, self.blank, self.closed = "text", None, False, None
                    continue
            self.read(row, line.rstrip(" \t\r"))

    def read(self, row, line):
        if self.prefix is not None:
            line = self.attach(line)
        host = self.stack[-1]
        # An open description list hosts no plus (C2-B-242).
        if line == "+" and self.open != "fence" and host.kind in (">", "-") and host.terms is None and self.takes_plus(row):
            self.open = self.pending = None
            self.start_attachment()
            return
        if "\t" in line:
            lead = LEADING_RE.match(line).group(0)
            line = lead.expandtabs(4) + line[len(lead):]
        owned, at, base = self.owners(line)
        rest, inside = line[at:], owned == len(self.stack)
        if self.open == "fence":
            closes = line == "---" if self.fence == "---" else rest.startswith(self.fence) and not rest.strip(self.fence[0])
            # Only a comment block closes on a line of another container (C2-B-109).
            if closes and (inside or self.fence[0] == "%"):
                if self.fence[0] == "`":
                    self.closed = (owned, False)
                self.open = None
                return
            if inside:
                if self.fence[0] == ":":
                    self.texts.append((self.note(), [rest]))
                return
            self.open = None
        comment = rest[:1] == "%" and COMMENT_RE.match(rest)
        if comment and not REGION_RE.match(rest):
            if self.open and self.open not in TAILS:
                # No code span runs across a comment line (C2-I-017).
                self.texts[-1][1].append(rest)
            return
        self.host, self.closed = self.closed, None
        above, self.blank = self.blank, not rest
        if self.blank or comment:
            self.open = None
            if self.blank or owned < len(self.stack):
                self.pending = None
            del self.stack[owned:]
            return
        metadata = rest[0] == "-" and FRONTMATTER_RE.match(line)
        if metadata and (row == 0 or metadata.group("format") and owned == 1 and (above or self.pending is not None)):
            self.reserve(self.pending)
            self.open, self.fence, self.pending = "fence", "---", None
            del self.stack[owned:]
            return
        if self.open and self.open not in TAILS and (self.open == "text" or inside and at - base > self.column):
            if not self.interrupts(rest, at - base, owned):
                self.texts[-1][1].append(rest)
                return
        tail = self.open in TAILS and at > 0 and (self.open == "link" or rest[0] == "{") and LINK_TAIL_RE.match(rest)
        if tail:
            self.open = None
            self.reserve(block_id(tail.group("attrs") or ""))
            return
        self.open = None
        if not inside:
            if self.stack[owned].kind == ">" and not above:
                self.host = (owned, False)
            self.pending = None
            del self.stack[owned:]
        self.open_blocks(row, line, at, base)

    def takes_plus(self, row):
        """Whether a plus attaches the block below it, past comments, to the item or quote above (C2-B-242)."""
        below = row + 1
        while below < len(self.lines) and COMMENT_RE.match(self.lines[below].lstrip()):
            below += 1
        return bool(self.lines[row - 1].strip(" \t\r>")) and self.starts_at_zero(below)

    def starts_at_zero(self, row):
        return row < len(self.lines) and self.lines[row][:1] not in ("", " ", "\t", "\r")

    def start_attachment(self):
        """Read the next lines as if they stood in the innermost container (C2-B-251)."""
        prefix, column = "", 0
        for container in self.stack:
            if container.kind == ">":
                prefix, column = prefix + "> ", 0
            elif container.column >= column:
                prefix += " " * (container.column + 1 - column)
                column = container.column + 1
        self.prefix, self.attached, self.host_depth = prefix, False, len(self.stack)

    def attach(self, line):
        """The line with the prefix of its attachment, or as it stands where that has ended (C2-B-250)."""
        depth, moved = self.host_depth, (self.prefix + line).rstrip()
        if self.open == "fence" or any(container.kind == ":" for container in self.stack[depth:]):
            return moved
        if not line or len(self.stack) < depth:
            self.prefix = None
            return line
        if COMMENT_RE.match(line.lstrip()):
            return moved
        if self.attached:
            owned, at, base = self.owners(moved)
            rest = moved[at:]
            goes_on = self.open == "text" or self.open and at - base > self.column
            target = self.stack[depth] if owned == depth < len(self.stack) else None
            # A caption of the attached block belongs to it, and the next item of an attached list,
            # unless it continues the list around it.
            if CAPTION_RE.match(rest):
                goes_on = self.closed and self.closed[0] == owned or target and target.kind == ">"
            elif target and target.kind == "-" and target.column == at - base and ITEM_RE.match(rest):
                goes_on = self.stack[depth - 1].sign != (rest[0] if rest[0] in "-*" else "1")
            elif goes_on:
                goes_on = rest and not self.interrupts(rest, at - base, owned)
            if owned <= depth and not goes_on:
                self.prefix = None
                return line
        self.attached = self.attached or not ATTR_LINE_RE.match(line)
        return moved

    def owners(self, line):
        """How many open containers own the line, and where its content and its columns start."""
        base, at, end = 0, 0, len(line)
        if line[:1] == " ":
            at = INDENT_RE.match(line).end()
        for depth, container in enumerate(self.stack):
            if container.kind == ">":
                if not QUOTE_RE.match(line, at):
                    return depth, at, base
                base = min(at + 2, end)
                at = INDENT_RE.match(line, base).end()
            elif at - base <= container.column and at < end:
                return depth, at, base
        return len(self.stack), at, base

    def interrupts(self, rest, column, owned):
        """Whether the line ends the text or heading above it (C2-B-013 to C2-B-021)."""
        if rest[0] in "`%:|*" and (
            CODE_RE.match(rest) or rest.startswith("%%%") or DIV_RE.match(rest) or ROW_RE.match(rest) or BREAK_RE.match(rest)
        ):
            return True
        if rest[0] == "^" and CAPTION_RE.match(rest):
            # Below an image alone on its line, or a quote of the same container.
            return self.host == (owned, False) or owned < len(self.stack) and self.stack[owned].kind == ">"
        marker = rest[0] not in "#=|>" and ITEM_RE.match(rest)
        term = rest[0] == ":" and TERM_RE.match(rest)
        if column == 0 and owned == 1 and self.note() is not None and (NOTE_RE.match(rest) or self.definition(rest)):
            return True
        if not marker and not term:
            return False
        # Only the items that share the quotes of this line count.
        items, columns, terms = [], [], []
        for depth, container in enumerate(self.stack):
            if container.kind == ">":
                if depth >= owned:
                    break
                items, columns, terms = [], [], []
            elif container.kind in ("-", "="):
                items.append(container.column)
                if container.kind == "-":
                    columns.append(container.column)
            elif container.kind == ":":
                # Behind a list marker around this div, a deeper marker is text (C2-B-235).
                items.append(None)
            terms.append(container.terms)
        if term:
            return column in terms
        if columns and column <= max(columns):
            return True
        first = marker.group("value") is None or marker.group("value") in ("1", "a", "A", "i", "I")
        return first and bool(items) and items[-1] is not None and items[-1] < column

    def open_blocks(self, row, line, at, base):
        """Open the containers and the block that start on this line."""
        while True:
            rest, column = line[at:], at - base
            own_id, self.pending = self.pending, None
            if rest[0] == "{" and ATTR_LINE_RE.match(rest):
                self.pending = block_id(rest) or own_id or ""
                self.stack[-1].terms = None
                return
            terms, self.stack[-1].terms = self.stack[-1].terms, None
            marker = rest[0] not in "#=|>" and ITEM_RE.match(rest)
            if rest[0] == ">" and QUOTE_RE.match(rest) and len(self.stack) < MAX_DEPTH:
                self.reserve(own_id)
                self.stack.append(Container(">"))
                base = at = at + 2
                at = INDENT_RE.match(line, at).end()
            elif marker and len(self.stack) < MAX_DEPTH:
                self.stack.append(Container("-", column))
                self.stack[-1].sign = rest[0] if rest[0] in "-*" else "1"
                self.reserve(own_id)
                if marker.group("attrs"):
                    self.reserve(block_id(marker.group("attrs")))
                at += marker.end()
                if self.prefix is None and line[at] == "+" and at + 1 == len(line) and self.starts_at_zero(row + 1):
                    below = self.lines[row + 1]
                    # The next item of the same list is none of the blocks that the plus attaches (C2-B-244).
                    sibling = (ITEM_RE.match(below) and self.stack[-1].sign == (below[0] if below[0] in "-*" else "1")
                               and all(container.kind in ("", ":") for container in self.stack[:-1]))
                    if not sibling and not below.startswith(("%%", "{")):
                        self.start_attachment()
                        return
            elif rest[0] == ":" and TERM_RE.match(rest) and (rest[1] == ":" or terms == column):
                self.reserve(own_id)
                self.stack[-1].terms = column
                if rest[1] == ":":
                    # A term runs on like a heading (C2-B-234).
                    self.open, self.column = "term", column
                    self.texts.append((self.note(), [rest[TERM_RE.match(rest).end():]]))
                    return
                self.stack.append(Container("=", column))
                at += TERM_RE.match(rest).end()
            elif rest[0] == "[" and at == 0 and len(self.stack) == 1 and NOTE_RE.match(rest):
                self.reserve(own_id)
                note = NOTE_RE.match(rest)
                key = note_key(note.group(1))
                # Only the first definition of a key is a footnote (C2-B-085).
                self.stack.append(Note("" if key in self.notes else key))
                self.notes.add(key)
                at = note.end()
            else:
                break
            if "\t" in line[:at]:
                gap = line[base:at].expandtabs(4)
                line, at = line[:base] + gap + line[at:], base + len(gap)
            # A caption or a row behind a new marker continues nothing above.
            self.host = None
            if at >= len(line) or line[at] == "%" and COMMENT_RE.match(line, at):
                return
        self.open_leaf(row, rest, at, column, own_id)

    def open_leaf(self, row, rest, at, column, own_id):
        if rest[0].isalnum():
            self.texts.append((self.note(), [rest]))
            self.open = "text"
            self.reserve(own_id)
            return
        heading = rest[0] in "#=" and HEADING_RE.match(rest)
        fence = rest[0] in "`:" and (CODE_RE.match(rest) or DIV_RE.match(rest))
        if heading:
            self.open, self.column = Heading(row, rest[heading.end():], own_id, self.note()), column
            self.headings.append(self.open)
            self.texts.append((self.open.note, self.open.parts))
        elif rest.startswith("%%%"):
            self.open, self.fence = "fence", rest[:len(rest) - len(rest.lstrip("%"))]
        elif fence:
            run = fence.group(1)
            if run[0] == "`" or rest[len(run):].lstrip(" ").startswith("|") and rest[len(run)] == " ":
                self.open, self.fence = "fence", run
            elif len(run) < len(rest) or not self.close_div(len(run)):
                self.stack.append(Container(":", size=len(run)))
                self.stack[-1].figure = bool(FIGURE_RE.match(rest))
            opener = ("{" in rest or '"' in rest) and not RAW_OR_VERSE_RE.match(rest) and OPENER_RE.match(rest)
            if opener:
                own_id = block_id(opener.group("attrs") or "") or own_id
                if run[0] == ":" and opener.group("title"):
                    self.texts.append((self.note(), [opener.group("title")]))
        elif at == 0 and len(self.stack) == 1 and self.definition(rest) and (rest[0] != "{" or not own_id):
            # An id above a snippet definition makes it text (C2-B-236).
            # An abbreviation runs on like a heading, a link definition takes what it lacks from the next line.
            self.open = "term" if rest[0] == "*" else None
            note, value = self.note(), []
            if rest[0] == "[":
                # Braces glued to the destination are a part of it (C2-B-089).
                link = LINK_DEFINITION_RE.match(rest)
                if not link.group("attrs"):
                    self.open = "title" if link.group("tail") else "link"
                own_id = block_id(link.group("attrs") or "") or own_id
            elif rest[0] == "{":
                # Its ids count here, its footnotes where it is used.
                snippet = SNIPPET_RE.match(rest)
                note, value = Snippet(snippet.group("name")), [snippet.group("value")]
            self.column = 0
            self.texts.append((note, value))
        elif rest[0] in "{:" and DIRECTIVE_RE.match(rest):
            self.texts.append((self.note(), [rest]))
            # Nothing carries the id above an include.
            own_id = rest[0] == ":" and (block_id(DIRECTIVE_RE.match(rest).group("attrs")) or own_id)
        elif rest[0] == "^" and self.host and self.host[0] == len(self.stack) and CAPTION_RE.match(rest):
            self.open, self.column = "term", column
            self.texts.append((self.note(), [rest]))
        else:
            self.texts.append((self.note(), [rest]))
            depth = len(self.stack)
            if rest[0] == "|" and ROW_RE.match(rest) or rest[0] == "+" and self.host == (depth, True) and rest[-1] == "|":
                self.closed = (depth, True)
                # A comment ends with its cell.
                cells = CELL_RE.sub(lambda match: "\n|" if match.group(0) == "|" else match.group(0), rest)
                self.texts[-1][1][:] = [cells]
                self.reserve_cells(cells)
            elif not (rest[0] == "*" and BREAK_RE.match(rest)):
                self.open = "text"
                if rest[0] in "!$" and FIGURE_LINE_RE.match(rest):
                    self.closed = (depth, False)
        self.reserve(own_id)

    def reserve_cells(self, rest):
        """Reserve the ids at the start of a cell and behind the last pipe of a row."""
        if "{" in rest:
            rest = inline_text(rest, self.ids)
            for attrs in ATTR_RUN_RE.finditer(rest):
                before = rest[:attrs.start()]
                if before.endswith(("|", "|=")) or before.endswith("| ") and not rest[attrs.end():].strip(" ."):
                    self.reserve(block_id(attrs.group(0)))

    def definition(self, rest):
        """Whether the line, at column 0 outside of every container, is a definition that holds no blocks."""
        return (rest[0] == "[" and LINK_DEFINITION_RE.match(rest) or rest[0] == "*" and ABBREVIATION_RE.match(rest)
                or rest[0] == "{" and SNIPPET_RE.match(rest))

    def note(self):
        """The key of the footnote whose body is open, or None."""
        return self.stack[1].key if len(self.stack) > 1 and isinstance(self.stack[1], Note) else None

    def close_div(self, size):
        """Close the innermost div that a bare colon run of this length can close (C2-B-125)."""
        for depth in range(len(self.stack) - 1, 0, -1):
            if self.stack[depth].kind != ":":
                break
            if self.stack[depth].size <= size:
                if self.stack[depth].figure:
                    self.closed = (depth, False)
                del self.stack[depth:]
                return True
        return False

    def reserve(self, own_id):
        if own_id:
            self.ids.add(own_id)


def note_key(label):
    return " ".join(label.split())


def inline_text(text, ids):
    """The text of a block without code, comments, destinations and attributes. Adds the ids that its elements set.

    An attribute block that stands behind no element keeps its id, for the cells of a table.
    """
    # The brackets that are open, and whether the last closing one closed a pair.
    depth, pair = 0, False

    def replace(match):
        nonlocal depth, pair
        block, plain = match.group("block"), match.group("plain")
        if plain:
            if plain == "[":
                depth += 1
            elif plain == "]":
                pair = depth > 0
                depth -= pair
            return plain
        if match.group("tail") and not pair:
            return match.group(0)
        attrs = not match.group("raw") and match.group("attrs") or block
        own_id = attrs and block_id(attrs)
        if own_id and block:
            before = text[match.start() - 1] if match.start() else " "
            if before not in "]*/}" or before == "]" and not pair:
                return "{#%s}" % own_id
        if own_id:
            ids.add(own_id)
        pair = False
        return match.group("mark") or "."

    return HIDDEN_RE.sub(replace, text)


def note_order(texts):
    """The keys of the footnotes that are referenced, in the order of their numbers (C2-H-087)."""
    marks, snippets, used = {}, {}, {}
    for note, text in texts:
        if isinstance(note, Snippet):
            snippets.setdefault(note.name, text)

    def keys(text, depth=0):
        for use, mark in MARK_OR_USE_RE.findall(text):
            if mark:
                yield note_key(mark)
            elif use in snippets and depth < 16:
                if use not in used:
                    used[use] = ()  # For a snippet that uses itself.
                    used[use] = list(dict.fromkeys(keys(snippets[use], depth + 1)))
                yield from used[use]

    for note, text in texts:
        if not isinstance(note, Snippet):
            marks.setdefault(note, []).extend(keys(text))
    # The marks inside a footnote count after those of the text and of the footnotes before it.
    order = [None]
    numbered = set(order)
    for note in order:
        for key in marks.get(note, ()):
            if key not in numbered:
                numbered.add(key)
                order.append(key)
    return order[1:]


def heading_ids(view):
    """Map every heading id in the view to its row.

    An explicit `{#id}` attribute line binds to the heading below it. Any other
    heading takes its slug, or the first free `slug-2`, `slug-3` and so on.
    """
    blocks = BlockReader(view.substr(sublime.Region(0, view.size())).split("\n"))
    taken = blocks.ids
    texts = [(note, "\n".join(parts)) for note, parts in blocks.texts]
    texts = [(note, inline_text(text, taken)) for note, text in texts
             if "{" in text or "[^" in text or isinstance(note, Snippet)]
    ids = {}
    suffixes = {}
    generated = {}
    for heading in blocks.headings:
        generated.setdefault(heading.note, []).append(heading)
    headings = generated.pop(None, [])
    if generated:
        # The headings of a footnote are numbered last, those of an unused one not at all (C2-H-025).
        for note in note_order(texts):
            headings += generated.get(note, [])
    for heading in headings:
        if heading.own_id:
            ids.setdefault(heading.own_id, heading.row)
            continue
        slug = unique = slugify(plain_text("\n".join(part for part in heading.parts if not COMMENT_RE.match(part))))
        while unique in taken:
            suffixes[slug] = suffixes.get(slug, 1) + 1
            unique = "%s-%d" % (slug, suffixes[slug])
        taken.add(unique)
        ids[unique] = heading.row
    return ids


class CarveGotoCrossrefCommand(sublime_plugin.TextCommand):
    """Jump from `</#id>` to the heading it points at."""

    def run(self, edit):
        target = self.crossref_under_cursor()
        if not target:
            sublime.status_message("Carve: no cross-reference under the cursor")
            return

        row = heading_ids(self.view).get(unicodedata.normalize("NFC", target))
        if row is None:
            sublime.status_message("Carve: no heading with id '%s'" % target)
            return

        point = self.view.text_point(row, 0)
        self.view.sel().clear()
        self.view.sel().add(sublime.Region(point))
        self.view.show_at_center(point)

    def crossref_under_cursor(self):
        for region in self.view.sel():
            line = self.view.line(region.begin())
            text = self.view.substr(line)
            offset = region.begin() - line.begin()
            before = None
            for match in CROSSREF_RE.finditer(text):
                if not match.start() <= offset <= match.end() or self.view.match_selector(
                    line.begin() + match.start(), LITERAL_SCOPES
                ):
                    continue
                if offset < match.end():
                    return match.group(1)
                before = match.group(1)
            if before:
                return before
        return None

    def is_enabled(self):
        return self.view.match_selector(0, "text.carve")


class CarveFormatCommand(sublime_plugin.TextCommand):
    """Run `carve fmt` over the buffer and replace it with the result.

    Formats the buffer contents (not the file on disk), so it works on unsaved
    changes and leaves the undo history intact.
    """

    def run(self, edit):
        source = self.view.substr(sublime.Region(0, self.view.size()))
        command = configured_command(self.view)
        if command is None:
            return
        try:
            proc = subprocess.Popen(
                command + ["fmt"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=os.path.dirname(self.view.file_name() or "") or None,
                startupinfo=_startupinfo(),
            )
            out, err = proc.communicate(source.encode("utf-8"), timeout=15)
        except FileNotFoundError:
            sublime.error_message(
                "Carve: '%s' not found on PATH.\n\n"
                "Install it (npm install -g @markup-carve/carve) or set "
                "\"carve_binary\" in settings (package, project, or view)." % command[0]
            )
            return
        except subprocess.TimeoutExpired:
            proc.kill()
            sublime.error_message("Carve: 'carve fmt' timed out")
            return

        if proc.returncode != 0:
            sublime.error_message(
                "Carve: 'carve fmt' failed\n\n%s" % err.decode("utf-8", "replace").strip()
            )
            return

        formatted = out.decode("utf-8")
        if formatted == source:
            sublime.status_message("Carve: already formatted")
            return

        self.view.replace(edit, sublime.Region(0, self.view.size()), formatted)
        sublime.status_message("Carve: formatted")

    def is_enabled(self):
        return self.view.match_selector(0, "text.carve")


class CarveFormatOnSave(sublime_plugin.EventListener):
    """Optional format-on-save, off unless "carve_format_on_save" is true."""

    def on_pre_save(self, view):
        if not view.match_selector(0, "text.carve"):
            return
        if not setting(view, "carve_format_on_save", False):
            return
        view.run_command("carve_format")


def import_format(path):
    """The `carve import --from` format for a path, or None."""
    if not path:
        return None
    return IMPORT_FORMATS.get(os.path.splitext(path)[1].lower())


class CarveImportCommand(sublime_plugin.WindowCommand):
    """Convert a Markdown or HTML file to a sibling .crv via `carve import`.

    Reads the file on disk, so unsaved edits in an open buffer are not included.
    """

    def run(self, paths=None):
        source = self.source_path(paths)
        fmt = import_format(source)
        if fmt is None:
            sublime.status_message("Carve: import needs a .md or .html file")
            return

        command = configured_command(self.window.active_view(), self.window)
        if command is None:
            return

        target = os.path.splitext(source)[0] + ".crv"
        if os.path.exists(target) and not sublime.ok_cancel_dialog(
            "Carve: %s already exists.\n\nOverwrite it?" % os.path.basename(target),
            "Overwrite",
        ):
            return

        sublime.set_timeout_async(lambda: self.convert(command, fmt, source, target), 0)

    def convert(self, command, fmt, source, target):
        try:
            proc = subprocess.Popen(
                command + ["import", "--from", fmt, source],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=os.path.dirname(source) or None,
                startupinfo=_startupinfo(),
            )
            out, err = proc.communicate(timeout=30)
        except FileNotFoundError:
            sublime.error_message(
                "Carve: '%s' not found on PATH.\n\n"
                "Install it (npm install -g @markup-carve/carve) or set "
                "\"carve_binary\" in settings (package, project, or view)." % command[0]
            )
            return
        except subprocess.TimeoutExpired:
            proc.kill()
            sublime.error_message("Carve: 'carve import' timed out")
            return

        if proc.returncode != 0:
            sublime.error_message(
                "Carve: 'carve import' failed\n\n%s" % err.decode("utf-8", "replace").strip()
            )
            return
        if not out.strip():
            sublime.error_message("Carve: 'carve import' produced no output")
            return

        try:
            write_atomically(target, out)
        except OSError as error:
            sublime.error_message(
                "Carve: could not write %s\n\n%s" % (os.path.basename(target), error)
            )
            return
        sublime.set_timeout(lambda: self.window.open_file(target), 0)

        name = os.path.basename(target)
        report = err.decode("utf-8", "replace").strip()
        if not report:
            sublime.status_message("Carve: imported %s" % name)
            return
        self.show_report("Carve: imported %s with messages from carve import:\n\n%s\n" % (name, report))
        sublime.status_message("Carve: imported %s, see the output panel" % name)

    def show_report(self, text):
        panel = self.window.create_output_panel("carve_import")
        panel.run_command("append", {"characters": text})
        self.window.run_command("show_panel", {"panel": "output.carve_import"})

    def source_path(self, paths):
        if paths:
            return paths[0] if len(paths) == 1 else None
        view = self.window.active_view()
        return view.file_name() if view else None

    def is_enabled(self, paths=None):
        return import_format(self.source_path(paths)) is not None

    def is_visible(self, paths=None):
        return self.is_enabled(paths)


# Lint reports `file:line:col rule - message`. A finding in an included file
# names that file relative to the include root and ends with its include chain.
# The 0.2 CLI writes `path:line:col: severity rule message`, the 0.1 CLI `path:line:col rule message`.
LINT_FILE_REGEX = r"^(.+?):([0-9]+):([0-9]+):? (.*)$"
INCLUDE_ROOT_NOTICE = (
    "Carve: this carve CLI has no `lint --include-root`, so includes are not "
    "followed (the Carve 0.2 CLI and later have it).\n"
)

_flag_support = {}


def _inside(path, folder):
    # No os.path.commonpath: plugins without .python-version run on Python 3.3.
    path = os.path.normcase(os.path.normpath(path))
    folder = os.path.normcase(os.path.normpath(folder)).rstrip(os.sep)
    return path.startswith(folder + os.sep)


def resolve_include_root(value, file_path, folders):
    """The `--include-root` for a lint run, or None to pass no flag.

    Returns (root, notice); notice is a line for the build panel or None.
    """
    file_dir = os.path.dirname(file_path)
    if value is False or value is None:
        return None, None
    if value == "file_dir":
        return file_dir, None
    if value is True or value == "project":
        containing = [f for f in folders if _inside(file_path, f)]
        return (max(containing, key=len) if containing else file_dir), None
    if isinstance(value, str):
        root = os.path.expanduser(value)
        if os.path.isabs(root) and os.path.isdir(root):
            return root, None
    notice = (
        "Carve: carve_lint_include_root %s is not \"project\", \"file_dir\", "
        "false or an existing absolute directory; using \"project\".\n"
        % json.dumps(value)
    )
    return resolve_include_root("project", file_path, folders)[0], notice


def shell_join(argv, windows=os.name == "nt"):
    if not windows:
        return " ".join(shlex.quote(arg) for arg in argv)
    # cmd.exe splits on an unquoted & or |, so quote every argument. A quote
    # inside (the --rules JSON) is escaped for the program's argv parser; a
    # trailing backslash would escape the closing quote.
    return " ".join('"%s"' % _windows_escape(arg) for arg in argv)


def _windows_escape(arg):
    arg = re.sub(r'(\\*)"', lambda m: m.group(1) * 2 + '\\"', arg)
    return arg + "." if arg.endswith("\\") else arg


def shell_argv(shell_cmd):
    """Run a command line the way Sublime's exec runs a build's shell_cmd.

    On macOS that is a login shell, so the PATH a GUI-launched Sublime lacks
    (npm or cargo globals) is the same for the probe as for the build.
    """
    if sys.platform == "darwin":
        return ["/usr/bin/env", "bash", "-l", "-c", shell_cmd], False
    if os.name == "nt":
        return shell_cmd, True
    return ["/usr/bin/env", "bash", "-c", shell_cmd], False


def build_env(env=None, path="", view_env=None):
    """The environment Sublime's exec gives a build, so the probe sees it too."""
    merged = os.environ.copy()
    if path:
        merged["PATH"] = os.path.expandvars(path)
    merged.update(env or {})
    merged.update(view_env or {})
    return {key: os.path.expandvars(value) for key, value in merged.items()}


def supports_include_root(command, root, env=None):
    """Whether `carve lint` accepts `--include-root`, probed from the root, where the build runs."""
    return _supports_lint_flag(command, ["--include-root", root], root, env)


def supports_no_includes(command, cwd, env=None):
    """Whether `carve lint` accepts `--no-includes`; a CLI without it follows no includes."""
    return _supports_lint_flag(command, ["--no-includes"], cwd, env)


def _supports_lint_flag(command, flag, cwd, env):
    """True or False when the CLI says so, None when the probe tells nothing.

    Probed by running it on empty input: carve-js lists `--include-root` under
    render in its help before lint took it, so the help text cannot tell.
    """
    env = env if env is not None else os.environ.copy()
    parts = [os.path.join(cwd, part) for part in command]
    if not os.path.dirname(command[0]):
        parts[0] = shutil.which(command[0], path=env.get("PATH"))
    key = (tuple(command), flag[0], cwd, tuple(_mtime(part) for part in parts), env.get("PATH"))
    if key not in _flag_support:
        argv, shell = shell_argv(shell_join(command + ["lint"] + flag))
        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=shell,
                cwd=cwd,
                env=env,
                startupinfo=_startupinfo(),
                start_new_session=os.name != "nt",
            )
        except OSError:
            return None
        try:
            _, err = proc.communicate(b"", timeout=15)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            try:
                proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            return None
        # Only a refusal names the flag; a failed launch or an unreadable root does not.
        if proc.returncode != 0 and flag[0].encode("ascii") not in err:
            return None
        _flag_support[key] = proc.returncode == 0
    return _flag_support[key]


def _mtime(path):
    try:
        return os.path.getmtime(path) if path else None
    except OSError:
        return None


LINT_RULES_NOTICE = (
    "Carve: carve_lint_rules must map rule ids to \"on\" or \"off\"; "
    "linting with the default rules.\n"
)


def lint_rules_args(value):
    """The `--rules` flag for a carve_lint_rules value, plus a notice.

    Empty or unset passes no flag, so the CLI keeps its own defaults.
    """
    if value is None or value == {}:
        return [], None
    # Rule ids are plain words, so the JSON needs no shell quoting beyond `"`.
    if not isinstance(value, dict) or not all(
        isinstance(key, str) and re.match(r"[A-Za-z0-9_./-]+\Z", key) and state in ("on", "off")
        for key, state in value.items()
    ):
        return [], LINT_RULES_NOTICE
    return ["--rules", json.dumps(value, sort_keys=True, separators=(",", ":"))], None


def lint_command(command, file_path, root, supported, rules=()):
    """The lint shell command and its working directory.

    `supported` tells whether the CLI takes `--include-root`, or `--no-includes`
    when `root` is None; None means unknown, and then includes stay off. An included file is reported relative to the include
    root, so the root is the working directory the result regex resolves paths
    against.
    """
    argv = command + ["lint"] + list(rules)
    if root is not None and supported:
        return shell_join(argv + ["--include-root", root, file_path]), root
    if root is None and supported is not False:
        argv.append("--no-includes")
    return shell_join(argv + [file_path]), os.path.dirname(file_path)


def project_root(value, folder):
    """The include root for a project-wide lint of `folder`, plus a notice.

    One run covers every file, so "project" and "file_dir" both mean the
    folder being linted.
    """
    if value is False or value is None:
        return None, None
    if value is True or value in ("project", "file_dir"):
        return folder, None
    return resolve_include_root(value, os.path.join(folder, "_"), [folder])


def project_lint_command(command, folder, root, supported, windows=os.name == "nt", rules=()):
    """Lint every .crv under `folder`; exit 1 if any file fails.

    As in `lint_command`, the include root is the working directory.
    """
    argv = command + ["lint"] + list(rules)
    start, cwd = ".", folder
    if root is not None and supported:
        argv += ["--include-root", root]
        if os.path.normpath(root) != os.path.normpath(folder):
            # -H follows a project folder that is itself a symlink.
            start, cwd = ("" if windows else "-H ") + shell_join([folder], windows=windows), root
    elif root is None and supported is not False:
        argv.append("--no-includes")
    if windows:
        # cmd.exe has no $(...) and its find searches text, so loop per file.
        return (
            'cmd /v:on /c "set e=0& (for /r %s %%f in (*.crv) do @%s \"%%f\" || set e=1)& exit !e!"'
            % (start, shell_join(argv, windows=True)),
            cwd,
        )
    # The shell outlives find so Sublime sees the exit code once output ends.
    return "find %s -name '*.crv' -exec %s {} +; exit $?" % (start, shell_join(argv, windows=False)), cwd


class CarveLintCommand(ExecCommand):
    """The Lint builds: `carve lint`, following includes within a root.

    With `project`, every .crv under the build's working_dir ($folder).
    """

    # Build options passed on to exec; shell_cmd, cmd and working_dir are ours.
    FORWARDED = ("env", "path", "encoding", "quiet", "word_wrap", "syntax")

    pending = 0

    def run(self, kill=False, file_regex=LINT_FILE_REGEX, project=False, working_dir="", **kwargs):
        # A cancel, or a newer build, drops a launch still waiting on its probe.
        self.pending += 1
        if kill:
            return super().run(kill=True)

        view = self.window.active_view()
        file_path = view.file_name() if view else None
        if project:
            # $folder is empty, or left unexpanded, when no folder is open.
            if working_dir.startswith("$"):
                working_dir = ""
            folder = working_dir or (os.path.dirname(file_path) if file_path else "")
            if not folder:
                sublime.status_message("Carve: open a folder to lint the project")
                return
        elif not file_path:
            sublime.status_message("Carve: save the file before linting it")
            return

        command = configured_command(view, self.window)
        if command is None:
            return
        value = setting(view, "carve_lint_include_root", "project")
        rules, rules_notice = lint_rules_args(lint_rules_setting(self.window, view))
        if project:
            root, notice = project_root(value, folder)

            def build(supported):
                return project_lint_command(command, folder, root, supported, rules=rules)
        else:
            root, notice = resolve_include_root(value, file_path, self.window.folders())

            def build(supported):
                return lint_command(command, file_path, root, supported, rules=rules)
        if rules_notice:
            notice = rules_notice + (notice or "")

        options = {key: kwargs[key] for key in self.FORWARDED if key in kwargs}
        options["file_regex"] = file_regex

        settings = view.settings() if view else None
        env = build_env(
            kwargs.get("env"), kwargs.get("path", ""), settings.get("build_env") if settings else None
        )

        # The first probe of a CLI starts a process, so keep it off the UI thread.
        ticket = self.pending

        def probe():
            if root is not None:
                supported = supports_include_root(command, root, env)
            else:
                supported = supports_no_includes(command, build(False)[1], env)
            sublime.set_timeout(
                lambda: self.launch(ticket, build, root, supported, notice, options), 0
            )

        sublime.set_timeout_async(probe, 0)

    def launch(self, ticket, build, root, supported, notice, options):
        if ticket != self.pending:
            return
        if root is not None and supported is False:
            notice = (notice or "") + INCLUDE_ROOT_NOTICE
        shell_cmd, working_dir = build(supported)
        super().run(shell_cmd=shell_cmd, working_dir=working_dir, **options)
        if notice and self.output_view is not None:
            self.output_view.run_command("append", {"characters": notice, "force": True})


def replace_output_command(command, output, windows=os.name == "nt", temp=None):
    """A shell command that writes the output of `command` to `output` once it succeeded.

    A plain redirect would empty an existing file before the command starts. A
    symlink, read-only or special file is written to, since a rename would replace it.
    """
    temp = temp or temp_sibling(output)
    exists = os.path.lexists(output)
    plain = os.path.isfile(output) and not os.path.islink(output)
    rename = not exists or (plain and os.access(output, os.W_OK))
    run = shell_join(command, windows=windows)
    if windows:
        temp, output = (shell_join([path], windows=True) for path in (temp, output))
        finish = "move /y %s %s > nul" % (temp, output)
        if not rename:
            finish = "copy /b /y %s %s > nul && del %s" % (temp, output, temp)
        return "%s > %s && %s || (del %s & exit 1)" % (run, temp, finish, temp)
    mode = "%o" % (os.stat(output).st_mode & 0o7777) if exists and rename else None
    cleanup = shlex.quote(shell_join(["rm", "-f", temp], windows=False))
    temp, output = shlex.quote(temp), shlex.quote(output)
    if not rename:
        return "trap %s EXIT; %s > %s && cat %s > %s" % (cleanup, run, temp, temp, output)
    chmod = " && chmod %s %s" % (mode, temp) if mode else ""
    return "trap %s EXIT; %s > %s%s && mv -f %s %s" % (cleanup, run, temp, chmod, temp, output)


def remove_later(path, tries=20):
    """Remove `path` once the killed process has let go of it, for up to two seconds."""

    def attempt(left):
        try:
            os.remove(path)
        except FileNotFoundError:
            # The process may still be about to create it.
            pass
        except OSError:
            if not left:
                return
        else:
            return
        if left:
            sublime.set_timeout_async(lambda: attempt(left - 1), 100)

    sublime.set_timeout_async(lambda: attempt(tries), 0)


class CarveBuildCommand(ExecCommand):
    """The format and render builds: a carve subcommand over the current file.

    With `to_file`, the output goes to the sibling file with that extension.
    """

    temp = None

    def run(self, kill=False, args=(), to_file=None, file_regex=LINT_FILE_REGEX, **kwargs):
        if kill:
            super().run(kill=True)
            # cmd.exe has no trap, so a killed render leaves its file behind.
            if self.temp:
                remove_later(self.temp)
                self.temp = None
            return

        view = self.window.active_view()
        file_path = view.file_name() if view else None
        if not file_path:
            sublime.status_message("Carve: save the file before building it")
            return
        command = configured_command(view, self.window)
        if command is None:
            return

        command = command + list(args) + [file_path]
        if to_file:
            output = os.path.splitext(file_path)[0] + to_file
            if os.path.isdir(output):
                sublime.error_message("Carve: cannot write %s, a folder has that name" % output)
                return
            self.temp = temp_sibling(output)
            shell_cmd = replace_output_command(command, output, temp=self.temp)
        else:
            shell_cmd = shell_join(command)
        options = {key: kwargs[key] for key in CarveLintCommand.FORWARDED if key in kwargs}
        super().run(
            shell_cmd=shell_cmd, working_dir=os.path.dirname(file_path), file_regex=file_regex, **options
        )


def _kill_tree(proc):
    """Kill a probe and the carve it started, not only the shell around it."""
    try:
        if os.name == "nt":
            subprocess.call(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                startupinfo=_startupinfo(),
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        proc.kill()


def _startupinfo():
    """Keep a console window from flashing on Windows."""
    if os.name != "nt":
        return None
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    return info
