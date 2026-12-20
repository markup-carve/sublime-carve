#!/usr/bin/env python3
"""Regenerate the paired div and figure contexts in the Sublime grammar."""
from pathlib import Path
import sys

SYNTAX = Path(__file__).resolve().parents[1] / "Carve.sublime-syntax"
START = "  # BEGIN GENERATED COLON CONTEXTS\n"
END = "  # END GENERATED COLON CONTEXTS\n"

# The runner expands opener captures only on pop, so the state must also
# identify which short runs can reach an ancestor. The fallback still tests
# the exact opener at every depth for arbitrarily long delimiters.
WIDTHS = range(3, 17)


def entry(name: str, body: str, header: str) -> str:
    lines = [f"  {name}-start:"]
    for width in WIDTHS:
        lines.extend([
            f"    - match: '(?=(:{{{width}}})(?!:))'",
            f"      set: [{body}-{width}, {header}]",
        ])
    lines.extend([
        "    - match: '(?=((:::+)))'",
        f"      set: [wide-close, {stack(body)}, {header}]",
    ])
    return "\n".join(lines)


def children(body: str, minimum: int, state: str) -> str:
    run = rf"^[ \t]*(?=((?>:{{{minimum},}}))"
    lines = []
    if body == "div":
        lines.extend([
            f"    - match: '{run}{{{{group_tail}}}})'",
            f"      push: [figure-{state}, figure-group-container]",
        ])
    lines.extend([
        f"    - match: '{run}{{{{container_tail}}}})'",
        f"      push: [{body}-{state}, container-header]",
        f"    - include: {body}-body",
    ])
    return "\n".join(lines)


def contexts(body: str, minimum: int) -> str:
    return "\n".join([
        f"  {body}-{minimum}:",
        "    - include: container-close",
        rf"    - match: '^(?=[ \t]*:{{{minimum},}}[ \t]*$)'",
        "      pop: true",
        children(body, minimum, str(minimum)),
    ])


# A wide body holds the shortest enclosing run as capture 2. A push or set
# cannot compare a capture, only a plain pop can, so a child wider than that
# run is split: a pop consumes the excess colons, then a fixed-width
# lookbehind recaptures the excess as capture 1 and the rest of the run as
# capture 2. The child keeps the minimum and closes on `\1\2`, its full width.
# The runner rejects variable-width lookbehind, so each excess needs its own
# rule. A lookup tree with fanout 4 tries 20 of them per wide opener, and
# `\G` anchors each: unanchored, they made a wide opener ten times dearer.
# A child more than MAX_GAP colons wider than the shortest run falls back to
# the lower bound of 17 (#142); no real document has a 1,025-colon excess.
FANOUT = (4, 4, 4, 4)
MAX_GAP = 1024
WIDE = WIDTHS.stop

# The excess colons are consumed before the header matches, so they take the
# opener scopes of each container kind here, in container-header order.
GROUP_SCOPE = "markup.other.figure-group.carve punctuation.definition.figure-group.carve"
KINDS = [
    (r" +\|", "markup.other.line-block.carve punctuation.definition.line-block.carve"),
    (r" +\\", "markup.other.local-hard-break.carve punctuation.definition.local-hard-break.carve"),
    (r" +>", "markup.quote.carve punctuation.definition.quote.carve"),
    (r" *(?:note|tip|warning|danger|info|success|example|quote)(?![-0-9A-Za-z_])",
     "markup.other.admonition.carve punctuation.definition.div.carve"),
    (r"{{container_tail}}", "markup.other.div.carve punctuation.definition.div.carve"),
]


def stack(body: str) -> str:
    return f"{body}-land, {body}-fallback, {body}-near, {body}-far, {body}-wide"


def splits(body: str, pop: int) -> list[str]:
    tails = ([("{{group_tail}}", GROUP_SCOPE)] if body == "div" else []) + KINDS
    lines = []
    for tail, scope in tails:
        # Test the tail before backtracking through the run for the split.
        run = rf"^[ \t]*(?=(?>:+){tail})(:{{1,{MAX_GAP}}})(?=\2"
        lines.extend([
            f"    - match: '{run}{tail})'",
            "      captures:",
            f"        1: {scope}",
            f"      pop: {pop}",
        ])
    return lines


def wide(body: str) -> str:
    # Only a pop can compare the saved minimum. Keep it on the near
    # frame so narrower siblings open normally without changing the
    # parent's width. Equal and split runs rebuild the whole stack.
    distant = rf"^(?=[ \t]*\2(?>:{{{MAX_GAP + 1},}}){{{{container_tail}}}})"
    lines = []
    for state, depth in (("wide", 4), ("far", 3), ("near", 2), ("fallback", 1)):
        lines.extend([
            f"  {body}-{state}:",
            r"    - match: '^[ \t]*\n'",
            r"    - match: '^(?=[ \t]*\2:*[ \t]*$)'",
            f"      pop: {depth + 1}",
        ])
        if state != "wide":
            lines.extend([
                r"    - match: '^(?=[ \t]*\2{{container_tail}})'",
                f"      pop: {depth}",
            ])
        lines.extend(splits(body, depth))
        if state in ("wide", "near"):
            lines.extend([
                f"    - match: '{distant}'",
                "      pop: true",
                f"    - include: {body}-body",
            ])
        else:
            if state == "far":
                lines.extend([
                    rf"    - match: '^(?=[ \t]*(?!\2):{{{WIDE + MAX_GAP + 1},}}{{{{container_tail}}}})'",
                    "      pop: true",
                ])
            lines.append(children(body, WIDE + MAX_GAP + 1, "distant"))
    return "\n".join([
        *lines,
        f"  {body}-distant:",
        "    - include: container-close",
        rf"    - match: '^(?=[ \t]*:{{{WIDE},}}[ \t]*$)'",
        "      pop: true",
        children(body, WIDE, "distant"),
    ])


def land(body: str) -> str:
    # Runs right after the consumed excess. Restore the parent frames the
    # split popped, then the child: deeper frames keep the same minimum.
    lines = []
    tree(lines, body, f"{body}-land", 1, MAX_GAP, FANOUT)
    # The kind frame holds both captures. A line block keeps it as its closer:
    # its stanza returns every bare run, and only the full width closes it.
    lines.extend([
        f"  {body}-kind:",
        r"    - match: '^[ \t]*(\1\2:*)[ \t]*$'",
        "      scope: markup.other.div.carve",
        "      captures:",
        "        1: punctuation.definition.div.carve",
        "      pop: 2",
        r"    - match: '^[ \t]*:{3,}[ \t]*$'",
        "      push: wide-line-block",
        "    - match: '\\G(?<=:)(?=:+ +\\|)'",
        "      push: [wide-line-block, line-block-header]",
    ])
    if body == "div":
        lines.extend([
            "    - match: '\\G(?<=:)(?=((:+)){{group_tail}})'",
            f"      set: [{stack('figure')}, figure-group-container]",
        ])
    lines.extend([
        "    - match: '\\G(?<=:)(?=((:+)){{container_tail}})'",
        f"      set: [{stack(body)}, container-header]",
    ])
    return "\n".join(lines)


def tree(lines: list[str], body: str, name: str, low: int, high: int, fanout: tuple[int, ...]) -> None:
    lines.append(f"  {name}:")
    if name == f"{body}-land":
        # A zero gap returns at column zero. Recapture the saved minimum
        # and let the ordinary wide body open the untouched header.
        lines.extend([
            r"    - match: '^(?=[ \t]*((:+)))'",
            f"      set: [{stack(body)}]",
        ])
    if not fanout:
        for gap in range(low, high + 1):
            lines.extend([
                f"    - match: '\\G(?<=(:{{{gap}}}))(?<!:{{{gap + 1}}})(?=(:+))'",
                f"      set: [{stack(body)}, gap-close, {body}-kind]",
            ])
        return
    size = (high - low + 1) // fanout[0]
    parts = [(start, start + size - 1) for start in range(low, high + 1, size)]
    for start, end in parts:
        lines.extend([
            f"    - match: '\\G(?<=:{{{start}}})(?<!:{{{end + 1}}})'",
            f"      set: {body}-land-{start}-{end}",
        ])
    for start, end in parts:
        tree(lines, body, f"{body}-land-{start}-{end}", start, end, fanout[1:])


def render() -> str:
    blocks = [entry("group", "figure", "figure-group-container")]
    for body in ("div", "figure"):
        blocks.append(entry(body, body, "container-header"))
        blocks.extend(contexts(body, width) for width in WIDTHS)
        blocks.append(wide(body))
        blocks.append(land(body))
    blocks.append("""  wide-close:
    - include: container-close
    - match: '^'
      pop: true

  wide-line-block:
    - match: '^(?=[ \\t]*:{3,}[ \\t]*$)'
      pop: true
    - include: line-block-content

  gap-close:
    - match: '^[ \\t]*\\n'
    - match: '^[ \\t]*(\\1\\2:*)[ \\t]*$'
      scope: markup.other.div.carve
      captures:
        1: punctuation.definition.div.carve
      pop: true
    - match: '^'
      pop: true""")
    return "\n\n".join(blocks) + "\n"


if __name__ == "__main__":
    text = SYNTAX.read_text(encoding="utf-8")
    before, rest = text.split(START)
    _, after = rest.split(END)
    updated = before + START + render() + END + after
    if "--check" in sys.argv:
        if updated != text:
            sys.exit("Run tools/generate-colon-contexts.py to refresh the colon contexts.")
    else:
        SYNTAX.write_text(updated, encoding="utf-8")
