#!/usr/bin/env python3
"""Generate the fenced-code language rules from tools/fence-languages.json.

The table is carve-grammars' `fence-languages/fence-languages.json`, vendored
byte for byte (tools/check-fence-languages-drift.sh compares it). Every row
with a `sublime` embed becomes one rule in each fence position:

- `code-blocks`, a fence at document level;
- `code-blocks-on-a-marker-line`, a fence on a list item's marker line;
- `code-blocks-at-a-body-column`, a fence at a list item's body column.

The two container contexts need a different opener (a marker line or an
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
ITEM_DIV_ESCAPE = r"^[ \t]+(\2\3*)\s*$|^(?=\S)|^(?!\1)(?={{list_item_line}})"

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
    lines += ["", "  code-blocks-in-an-item-div:"]
    emit_container(lines, BODY, ["2: punctuation.definition.raw.begin.carve"], 4, ITEM_DIV_ESCAPE)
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
