#!/usr/bin/env python3
"""Generate the fenced-code language rules from tools/fence-languages.json.

The table is carve-grammars' `fence-languages/fence-languages.json`, vendored
byte for byte (tools/check-fence-languages-drift.sh compares it). Every row
with a `sublime` embed becomes one rule in each fence position:

- `code-blocks`, a fence at document level;
- `code-blocks-on-a-marker-line`, a fence on a list item's marker line;
- `code-blocks-at-a-body-column`, a fence at a list item's body column;
- `item-fence-line`, a fence behind several markers or a footnote marker, and
  a fence in a div on a marker line.

A pattern cannot count, so what depends on a column has one rule per column:
`item-fence-column` and `item-heading-column` by the column of the last marker
or the heading, `item-div-columns` by the item's indent.

The other two container contexts need a different opener (a marker line or an
indent) and a different closer (the item's boundary), so they are generated
whole; `code-blocks` keeps its hand-written no-language fallback after the
generated rules.

Run with no arguments to rewrite the generated blocks in place; `--check`
exits 1 when they are stale.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SYNTAX = ROOT / "Carve.sublime-syntax"
TABLE = ROOT / "tools" / "fence-languages.json"

DOC_BEGIN = "    # --- BEGIN GENERATED FENCE LANGUAGES (tools/generate-fence-languages.py) ---"
DOC_END = "    # --- END GENERATED FENCE LANGUAGES ---"
BEGIN = "  # --- BEGIN GENERATED CONTAINER FENCES (tools/generate-fence-languages.py) ---"
END = "  # --- END GENERATED CONTAINER FENCES ---"

# The language token ends where grammar.ebnf's `language_info` class ends, not
# at `\b`: `c\+\+\b` can never match, and `c\b` claimed `c++` and `c#`.
BOUNDARY = r"(?![A-Za-z0-9_+#./-])"
# A language word is ASCII (C2-B-225); one space at most precedes it (C2-B-122).
LANGUAGE_WORD = r"[A-Za-z0-9_+#./-]+"
# A backtick in the info string makes no opener (C2-B-118): ```js``` is code.
NO_BACKTICK = r"(?=[^`\n]*$)"

DOC_OPENER = r"^[ \t]*((`)\2{2,}) ?"
DOC_CAPTURES = ["1: punctuation.definition.raw.begin.carve"]
DOC_ESCAPE = r"^[ \t]*(\1\2*)\s*$"

# Groups 1-6 (indent, bullet, ordered, definition, glued attribute block,
# task) come first, so the fence is group 7 and its character group 8. The
# attribute block is spelled as `lists` spells it: a quoted value may hold `}`.
ATTRS = r"""\{(?:"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|[^}"'\n])*\}"""
# Only `A.` takes two spaces before a task, also behind its attributes.
MARKER_LINE = (
    r"^([ \t]*)(?!(?![A-Z]+\.)[^ \t\n{]+(?:" + ATTRS + r")+  \[[^\n]\] )(?:([-*])|([0-9]+[.)]|{{alpha_marker}}|\.)|(:))"
    r"((?:" + ATTRS + r")+)?"
    r" +((?:(?<=[^ \t] )|(?<=[A-Z]\.  )|(?<=\}  ))\[[ xX\-_>?/!]\] +)?((`)\8{2,}) ?"
)
MARKER_CAPTURES = [
    "2: markup.list.unnumbered.carve punctuation.definition.list.begin.carve",
    "3: markup.list.numbered.carve punctuation.definition.list.begin.carve",
    "4: markup.list.definition.carve punctuation.definition.list.begin.carve",
    "5: meta.attributes.carve entity.other.attribute-name.carve",
    "6: constant.language.task-list.carve",
    "7: punctuation.definition.raw.begin.carve",
]
# The closer is indented; a non-blank line that does not reach past the
# marker's own indent is the item's boundary and ends an unclosed fence.
MARKER_ESCAPE = r"^[ \t]+(\7\8*)\s*$|^(?![ \t]*$)(?!\1[ \t])"

BODY = r"^([ \t]+)((`)\3{2,}) ?"
# The body sits AT the opener's indent, so the boundary is a line that does
# not reach it.
BODY_ESCAPE = r"^[ \t]+(\2\3*)\s*$|^(?![ \t]*$)(?!\1)"

# In a div on a marker line the body may stand left of the opener, an item not.
ITEM_DIV_BOUNDARY = r"^(?=\S)|^(?!\1)(?={{list_item_line}})"

# The columns with a rule of their own; past them a fence is plain and a
# heading ends with its line.
FENCE_COLUMNS = range(0, 17)
HEADING_COLUMNS = range(2, 25)
# The first opener is consumed: an escape that tests the line start must not
# see the opener's own line.
FIRST_OPENER = r"(?:([-*])|([0-9]+[.)]|{{alpha_marker}}|\.)|(:)|(\[\^)([^\]\n]+)(\]:))"
FIRST_CAPTURES = (
    "markup.list.unnumbered.carve punctuation.definition.list.begin.carve",
    "markup.list.numbered.carve punctuation.definition.list.begin.carve",
    "markup.list.definition.carve punctuation.definition.list.begin.carve",
    "meta.footnote.definition.carve punctuation.definition.footnote.carve",
    "meta.footnote.definition.carve constant.other.footnote.carve",
    "meta.footnote.definition.carve punctuation.definition.footnote.carve",
)
MARKER = r"(?:([-*])|([0-9]+[.)]|{{alpha_marker}}|\.)|(:)(?= +(?!\[[^\n]\] )))(?={{item_rest}}{{item_open}}*"

QUOTE_DEPTHS = range(1, 5)

WRAPPED = (
    ("highlight", "=", "markup.highlight.carve", " string.other.highlight.carve", "punctuation.definition.highlight.carve"),
    ("bold", r"\*", "markup.bold.carve", "", "punctuation.definition.bold.carve"),
    ("italic", "/", "markup.italic.carve", "", "punctuation.definition.italic.carve"),
    ("underline", "_", "markup.underline.carve", "", "punctuation.definition.underline.carve"),
    ("strike", "~", "markup.strikethrough.carve", " string.other.strikethrough.carve", "punctuation.definition.strike.carve"),
    ("superscript", r"\^", "markup.superscript.carve", " string.other.superscript.carve", "punctuation.definition.superscript.carve"),
    ("subscript", ",", "markup.subscript.carve", " string.other.subscript.carve", "punctuation.definition.subscript.carve"),
    ("inserted", r"\+", "markup.inserted.critic.carve", " markup.inserted.carve", "punctuation.definition.critic.carve"),
    ("deleted", "-", "markup.deleted.critic.carve", " markup.deleted.carve", "punctuation.definition.critic.carve"),
    ("note", "#", "comment.block.critic.carve", " comment.block.content.carve", "punctuation.definition.critic.carve"),
)
# A list line ends the paragraph of an item, not one at document level.
WRAPPED_BOUNDARIES = {
    "": r"[ \t]*$|{{block_interrupt}}|{{list_item_line}}",
    "-in-prose": r"[ \t]*$|{{block_interrupt}}",
}
WRAPPED_LINES = 6
WRAPPED_INLINE = (
    "raw-inline", "inline-literal", "inline-code", "math", "citations", "crossrefs", "links", "images",
    "footnotes", "critic-markup", "sup-sub", "highlight", "forced-emphasis", "snippet-use",
    "attached-attributes", "autolink", "extension-inline", "emphasis", "mentions-tags", "hard-breaks",
    "smart-typography",
)

SPECIALS = set("\\.^$|?*+()[]{}")


# Letter case is spelled out: `(?i:)` folds non-ASCII letters such as `ſ`
# onto ASCII ones, and a language word is ASCII (C2-B-225).
def ascii_char(c):
    if c.isascii() and c.isalpha():
        return f"[{c.lower()}{c.upper()}]"
    return "\\" + c if c in SPECIALS else c


def languages():
    table = json.loads(TABLE.read_text(encoding="utf-8"))
    out = []
    for row in table["languages"]:
        embed = row["sublime"]
        if embed is None:
            continue
        words = "|".join("".join(ascii_char(c) for c in w) for w in row["words"])
        out.append((f"(?:{words})", embed))
    return out


def quote(regex):
    return "'" + regex.replace("'", "''") + "'"


def embed_context(embed):
    return "fence-embed-" + re.sub(r"[^a-z0-9]+", "-", embed.lower().replace("+", "p").removeprefix("scope:")).strip("-")


def emit(lines, indent, opener, captures, lang_group, escape, note=False, guard=""):
    pad = " " * indent
    for names, embed in languages():
        lines += [
            f"{pad}- match: {quote(opener + guard + '(' + names + ')' + BOUNDARY)}",
            f"{pad}  captures:",
            *(f"{pad}    {c}" for c in captures),
            f"{pad}    {lang_group}: entity.name.type.language.carve",
        ]
        if note and embed == "document":
            lines += [
                f"{pad}  # Not `main`: main's `set` swaps out the embed's base and the outer",
                f"{pad}  # fence then closes on an inner one.",
            ]
        lines += [
            f"{pad}  embed: {embed_context(embed)}",
            f"{pad}  escape: {quote(escape)}",
            f"{pad}  escape_captures:",
            f"{pad}    1: punctuation.definition.raw.end.carve",
        ]


def emit_container(lines, opener, captures, lang_group, escape):
    # In a list item a word glued to a backtick falls through to the plain
    # fence below, as before ASCII language words; the document level keeps
    # reading such a line as a fence, so no inline span runs into the next.
    emit(lines, 4, opener, captures, lang_group, escape, guard=NO_BACKTICK)
    # Another language word, then no language at all, whose first part may
    # stand glued to the run (C2-B-254).
    # A glued `=FORMAT` is a raw block, not a code fence.
    base = opener.removesuffix(" ?") + "(?!=)"
    for regex, embed, lang in (
        (base + " ?(" + LANGUAGE_WORD + ")", "fence-plain", True),
        (base, "fence-plain-first", False),
    ):
        lines += [
            f"    - match: {quote(regex)}",
            "      captures:",
            *(f"        {c}" for c in captures),
            *([f"        {lang_group}: entity.name.type.language.carve"] if lang else []),
            f"      embed: {embed}",
            f"      escape: {quote(escape)}",
            "      escape_captures:",
            "        1: punctuation.definition.raw.end.carve",
        ]


def past_column(column):
    """Whitespace that reaches past `column`, counted from the item's indent."""
    return rf"(?: {{{column}}}[ \t]" + (r"| {0,3}\t)" if column < 4 else ")")


def rule(lines, regex, *rest):
    lines += [f"    - match: {quote(regex)}", *(f"      {line}" for line in rest)]


def first_captures(group):
    return ("captures:", *(f"  {group + i}: {scope}" for i, scope in enumerate(FIRST_CAPTURES)))


def emit_columns(lines):
    """The fences, headings and divs whose end depends on a column."""
    end = ("escape_captures:", "  1: punctuation.definition.raw.end.carve")
    lines += ["", "  code-blocks-behind-markers:"]
    rule(lines, r"^(?=[ \t]*{{first_open}})(?={{marker_fence}})", "push: item-fence-column")

    # The outer escape wins, so the languages below need none of their own.
    # Sublime reuses the escape of an earlier embed with the same target and
    # captures, so each escape gets a target of its own, and the empty group
    # keeps the captures below apart from those of a fence at document level.
    lines += ["", "  item-fence-column:"]
    for column in FENCE_COLUMNS:
        rule(
            lines,
            rf"^(?={{{{marker_fence}}}})([ \t]*)(?=[^\n]{{{column}}}(?:{{{{first_open}}}}|{{{{footnote_open}}}})((`)\3{{2,}}))" + FIRST_OPENER,
            *first_captures(4),
            f"embed: item-fence-at-{column}",
            "escape: " + quote(rf"^(?=\1{past_column(column)})[ \t]+(\2\3*)\s*$|^(?![ \t]*$)(?!\1{past_column(column)})"),
            *end,
        )
    # The text below a fence is not lazy: at column 0 the list is over too.
    rule(lines, r"^(?=[^ \t\n])(?!{{list_item_line}})", "pop: 2")
    rule(lines, "", "pop: true")

    lines += ["", "  item-fence-line:", "    - include: item-openers"]
    rule(
        lines, r"(`{3,})(=)([^\s`~]+)\s*$",
        "captures:", "  1: punctuation.definition.raw.begin.carve", "  2: punctuation.definition.raw.format.carve",
        "  3: entity.name.type.format.carve", "set: item-raw-content",
    )
    emit_container(lines, r"()((`)\3{2,}) ?", ["2: punctuation.definition.raw.begin.carve"], 4, "(?!)")
    names = ["item-div-fence", *(f"item-div-fence-{c}" for c in FENCE_COLUMNS), *(f"item-fence-at-{c}" for c in FENCE_COLUMNS)]
    for name in names:
        lines += ["", f"  {name}:", "    - meta_include_prototype: false"]
        rule(lines, "", "push: item-fence-line")

    lines += ["", "  code-blocks-in-an-item-div:"]
    rule(
        lines, r"^([ \t]+)(?=((`)\3{2,}))(?={{plain_fence}})", "embed: item-div-fence",
        "escape: " + quote(r"^[ \t]+(\2\3*)\s*$|" + ITEM_DIV_BOUNDARY), *end,
    )

    lines += ["", "  item-line-block-column:"]
    for column in FENCE_COLUMNS:
        rule(
            lines,
            rf"^([ \t]*)(?=[^\n]{{{column}}}(?:{{{{first_open}}}}|{{{{footnote_open}}}})(:::+) )" + FIRST_OPENER,
            *first_captures(3), f"set: [item-line-block-body-{column}, item-line-block-line]",
        )
    rule(lines, "", "pop: true")
    for column in FENCE_COLUMNS:
        lines += ["", f"  item-line-block-body-{column}:"]
        rule(lines, rf"^(?![ \t]*$)(?!\1{past_column(column)})", "pop: true")
        rule(
            lines, r"^[ \t]*(\2:*)[ \t]*$", "scope: markup.other.line-block.carve",
            "captures:", "  1: punctuation.definition.line-block.carve", "pop: true",
        )
        lines.append("    - include: line-block-content")

    # Only a line past the last marker continues the row (`+ cell |`).
    lines += ["", "  item-table-column:"]
    for column in FENCE_COLUMNS:
        rule(
            lines,
            rf"^([ \t]*)(?=[^\n]{{{column}}}(?:{{{{first_open}}}}|{{{{footnote_open}}}})\|)" + FIRST_OPENER,
            *first_captures(2), f"set: [item-table-next-row-{column}, item-table-line]",
        )
    rule(lines, "", "set: item-table-line")
    for column in FENCE_COLUMNS:
        lines += ["", f"  item-table-next-row-{column}:"]
        rule(lines, rf"^(?!\1{past_column(column)}[ \t]*\+)", "pop: true")
        lines.append("    - include: table-next-row")

    lines += ["", "  item-heading-column:"]
    for column in HEADING_COLUMNS:
        rule(lines, rf"^([ \t]*)(?=[^\n]{{{column - 1}}} {{{{heading_run}}}})" + FIRST_OPENER, *first_captures(2), f"set: [item-heading-lines-{column}, item-heading-line]")
    rule(lines, "", "set: item-heading-line")
    for column in HEADING_COLUMNS:
        lines += ["", f"  item-heading-lines-{column}:"]
        rule(lines, rf"^(?!\1{past_column(column)}[ \t]*\S)", "pop: true")
        lines.append("    - include: item-heading-lines")

    captures = ("captures:", *(f"  {c}" for c in MARKER_CAPTURES[:3]))
    div, group = r"(:::+)(?! +\|){{container_tail}})", r"(:::+){{group_tail}})"
    for name, tails, kinds in (
        ("item-div-columns", r"{{group_tail}}|(?! +\|){{container_tail}}", ((group, "figure-item-body", "figure-item-line"), (div, "item-body", "item-line"))),
        ("figure-item-div-columns", r"(?! +\|){{container_tail}}", ((div, "figure-item-body", "item-line"),)),
    ):
        # One pattern per line of text, the columns behind it.
        lines += ["", f"  {name}:"]
        rule(
            lines, rf"^(?=[^\n]{{0,16}}{{{{first_open}}}}:::)(?=[ \t]*{MARKER}:::+(?:{tails})))",
            f"push: {name[:-1]}",
        )
        lines += ["", f"  {name[:-1]}:"]
        for tail, body, line in kinds:
            for column in FENCE_COLUMNS:
                rule(
                    lines, rf"^(?=[^\n]{{{column}}}{{{{first_open}}}}:::)([ \t]*)" + MARKER + tail,
                    *captures, f"set: [{body}-{column}, {line}]",
                )
        rule(lines, "", "pop: true")
    for column in FENCE_COLUMNS:
        lines += ["", f"  code-blocks-in-an-item-div-{column}:"]
        rule(
            lines, r"^[ \t]+(?=((`)\2{2,}))(?={{plain_fence}})", f"embed: item-div-fence-{column}",
            "escape: " + quote(rf"^[ \t]+(\1\2*)\s*$|^(?= {{0,{column}}}[^ \t\n])"), *end,
        )
        for body, content in (("item-body", "div-body"), ("figure-item-body", "figure-item-children")):
            lines += ["", f"  {body}-{column}:"]
            rule(lines, rf"^(?= {{0,{column}}}[^ \t\n])", "pop: true")
            lines.append("    - include: item-div-close")
            lines += [f"    - include: code-blocks-in-an-item-div-{column}", f"    - include: {content}"]


def emit_quote_tables(lines):
    """A `+` row belongs to the table above it only at the same quote depth."""
    lines += ["", "  quote-tables:"]
    for depth in QUOTE_DEPTHS:
        rule(
            lines, rf"^(?=(?:[ \t]*>){{{depth}}}[ \t]+\|.*{{{{row_end}}}})",
            f"push: [quote-table-next-row-{depth}, quote-table-start]",
        )
    lines += ["", "  quote-table-start:", "    - meta_scope: markup.quote.carve"]
    rule(lines, ">", "scope: punctuation.definition.quote.carve")
    rule(lines, r"(?=\|)", "set: quote-table-row")
    for depth in QUOTE_DEPTHS:
        lines += ["", f"  quote-table-next-row-{depth}:"]
        rule(lines, rf"^(?!(?:[ \t]*>){{{depth}}}[ \t]+\+)", "pop: true")
        lines.append("    - include: quote-table-next-row")


def emit_wrapped_spans(lines):
    """Braced spans that close on a later line of their paragraph.

    An unclosed opener makes its lines be read again, so no body nests another
    wrapped span, a body ends after WRAPPED_LINES lines, and of several openers
    of a kind on a line only the last one starts a span.
    """
    for suffix, boundary in WRAPPED_BOUNDARIES.items():
        # One pattern in the paragraph, the ten kinds behind it.
        lines += ["", f"  wrapped-spans{suffix}:"]
        rule(lines, r"(?=\{([=*/_~^,+#-])(?![^\n]{1,200}\{\1))(?!\{.?{{opener_attr_rest}})", f"push: wrapped-kinds{suffix}")
        lines += ["", f"  wrapped-kinds{suffix}:"]
        for name, mark, *_ in WRAPPED:
            context = f"wrapped-{name}{suffix}"
            rule(
                lines, rf"(?=\{{{mark}(?!{{{{opener_attr_rest}}}}))",
                f"branch_point: {context}", f"branch: [{context}, wrapped-span-text]",
            )
        rule(lines, "", "pop: true")
        for name, mark, scope, content, punctuation in WRAPPED:
            context = f"wrapped-{name}{suffix}"
            marker = f"scope: {scope} {punctuation}"
            lines += ["", f"  {context}:"]
            rule(lines, rf"\{{{mark}", marker, f"set: {context}-body")
            for number in range(1, WRAPPED_LINES + 1):
                body = f"{context}-body" + (f"-{number}" if number > 1 else "")
                lines += ["", f"  {body}:", f"    - meta_content_scope: {scope}{content}"]
                rule(lines, rf"{mark}\}}", marker, "pop: true")
                rule(lines, rf"^(?={boundary})|(?<!\n)\z", f"fail: {context}")
                if number < WRAPPED_LINES:
                    rule(lines, r"\n", f"set: {context}-body-{number + 1}")
                else:
                    rule(lines, r"\n", f"fail: {context}")
                if name in ("bold", "italic"):
                    # The closing brace takes its mark before a bare pair does.
                    rule(lines, rf"{mark}(?=[^{mark}\n]+{mark}\}})")
                lines.append(f"    - include: wrapped-span-{'verbatim' if name == 'note' else 'inline'}")
                # Code that wraps itself comes first, so the opener stays text.
                rule(lines, "`", f"fail: {context}")
    lines += ["", "  wrapped-span-text:"]
    rule(lines, r"\{.", "pop: true")
    lines += ["", "  wrapped-span-verbatim:"]
    rule(lines, r"\\.")
    rule(lines, r"(`+)(?!`).*?(?<!`)\1(?!`)")
    lines += ["", "  wrapped-span-inline:"]
    lines += [f"    - include: {name}" for name in WRAPPED_INLINE]


def emit_embeds(lines):
    # The opener's rest is the header (attribute blocks, C2-B-254); the code
    # starts on the next line, so each embed runs header, then body.
    for embed in sorted({embed for _, embed in languages()}):
        name = embed_context(embed)
        lines += [
            "",
            f"  {name}:",
            "    - meta_include_prototype: false",
            "    - match: ''",
            f"      push: [{name}-body, code-fence-header]",
            "",
            f"  {name}-body:",
            "    - meta_include_prototype: false",
            # At the opener's line break, where the one-rule embed began: the
            # CSV and TSV syntaxes read that break before their header row.
            "    - match: ''",
            f"      embed: {embed}",
            "      embed_scope: markup.raw.block.fenced.code.carve",
            "      escape: '(?!)'",
        ]


def render_document():
    lines = [DOC_BEGIN, "    # Do not edit by hand: change tools/fence-languages.json and run the script."]
    emit(lines, 4, DOC_OPENER, DOC_CAPTURES, 3, DOC_ESCAPE, note=True)
    lines.append(DOC_END)
    return "\n".join(lines) + "\n"


def render_containers():
    lines = [
        BEGIN,
        "  # Do not edit by hand: change tools/fence-languages.json and run the script.",
        "  code-blocks-on-a-marker-line:",
    ]
    emit_container(lines, MARKER_LINE, MARKER_CAPTURES, 9, MARKER_ESCAPE)
    lines += ["", "  code-blocks-at-a-body-column:"]
    emit_container(lines, BODY, ["2: punctuation.definition.raw.begin.carve"], 4, BODY_ESCAPE)
    emit_columns(lines)
    emit_quote_tables(lines)
    emit_wrapped_spans(lines)
    emit_embeds(lines)
    lines.append(END)
    return "\n".join(lines) + "\n"


def splice(text, begin, end, block):
    pattern = re.compile(re.escape(begin) + r".*?" + re.escape(end) + r"\n", re.S)
    if len(pattern.findall(text)) != 1:
        raise SystemExit(f"Expected exactly one block starting {begin.strip()!r} in {SYNTAX.name}")
    return pattern.sub(lambda _: block, text)


def main():
    text = SYNTAX.read_text(encoding="utf-8")
    updated = splice(text, DOC_BEGIN, DOC_END, render_document())
    updated = splice(updated, BEGIN, END, render_containers())
    count = len(languages())
    if "--check" in sys.argv:
        if updated != text:
            print(
                "Carve.sublime-syntax fence languages are out of sync with tools/fence-languages.json.\n"
                "Run tools/generate-fence-languages.py and commit the result.",
                file=sys.stderr,
            )
            return 1
        print(f"generate-fence-languages: {count} language row(s) in sync.")
        return 0
    SYNTAX.write_text(updated, encoding="utf-8")
    print(f"generate-fence-languages: wrote {count} language row(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
