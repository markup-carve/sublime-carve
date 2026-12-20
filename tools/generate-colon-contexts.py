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


# A plain pop can compare a capture, but a push or set cannot. Use the
# number of frames popped to select a zero-width split on the child line.
# Capture 1 is the whole opener and capture 2 the shared minimum prefix.
# Each supported gap needs its own frame, so no table covers every width:
# a child more than MAX_GAP colons wider than the shortest enclosing run
# falls back to the lower bound (#142). The table costs grammar size
# (quadratic) and frames on each wide opener, never other body lines.
MAX_GAP = 64
GAPS = range(1, MAX_GAP + 1)


def stack(body: str, gaps: range = GAPS) -> str:
    states = [f"{body}-gap-{gap}" for gap in reversed(gaps)]
    frames = ["far-dispatch", "far", "dispatch", "wide"]
    return ", ".join([*states, *(f"{body}-{frame}" for frame in frames)])


def guards(body: str, *, distant: bool = False) -> str:
    # The fallback stays above the gap frames so a closed distant child
    # cannot disable exact dispatch for subsequent nearby siblings.
    # Each body tests one guard per line and reaches the gap table through
    # a dispatch frame, so the table size does not cost lines that open no
    # wide child.
    state = "far" if distant else "wide"
    lines = [
        f"  {body}-{state}:",
        r"    - match: '^[ \t]*\n'",
        r"    - match: '^(?=[ \t]*\2:*[ \t]*$)'",
        f"      pop: {len(GAPS) + (2 if distant else 4)}",
    ]
    if distant:
        lines.extend([
            rf"    - match: '^(?=[ \t]*\2:{{1,{len(GAPS)}}}{{{{container_tail}}}})'",
            "      pop: 1",
            children(body, WIDTHS.stop, "distant"),
            f"  {body}-far-dispatch:",
            *gap_guards(0),
        ])
    else:
        lines.extend([
            rf"    - match: '^(?=[ \t]*\2:+{{{{container_tail}}}})'",
            "      pop: 1",
            f"    - include: {body}-body",
            f"  {body}-dispatch:",
            *gap_guards(2),
            rf"    - match: '^(?=[ \t]*\2(?>:{{{GAPS.stop},}}){{{{container_tail}}}})'",
            "      pop: 1",
        ])
    return "\n".join(lines)


def gap_guards(offset: int) -> list[str]:
    lines = []
    for gap in GAPS:
        lines.extend([
            rf"    - match: '^(?=[ \t]*\2:{{{gap}}}{{{{container_tail}}}})'",
            f"      pop: {gap + offset}",
        ])
    return lines


def gap_context(body: str, gap: int) -> str:
    # Restore only the popped frames. Deeper frames still hold the same minimum.
    prefix = rf"^[ \t]*(?=((:{{{WIDTHS.stop},}}):{{{gap}}})"
    parent = f"{stack(body, range(1, gap + 1))}, wide-close"
    lines = [f"  {body}-gap-{gap}:"]
    if body == "div":
        lines.extend([
            f"    - match: '{prefix}{{{{group_tail}}}})'",
            f"      set: [{parent}, {stack('figure')}, figure-group-container]",
        ])
    lines.extend([
        f"    - match: '{prefix}{{{{container_tail}}}})'",
        f"      set: [{parent}, {stack(body)}, container-header]",
    ])
    return "\n".join(lines)


def far_context(body: str) -> str:
    # Preserve the old lower-bound check for distant widths. The parent
    # retains its own minimum even after a distant child closes.
    return "\n".join([
        guards(body, distant=True),
        f"  {body}-distant:",
        "    - include: container-close",
        rf"    - match: '^(?=[ \t]*:{{{WIDTHS.stop},}}[ \t]*$)'",
        "      pop: true",
        children(body, WIDTHS.stop, "distant"),
    ])


def render() -> str:
    blocks = [entry("group", "figure", "figure-group-container")]
    for body in ("div", "figure"):
        blocks.append(entry(body, body, "container-header"))
        blocks.extend(contexts(body, width) for width in WIDTHS)
        blocks.append(guards(body))
        blocks.append(far_context(body))
        blocks.extend(gap_context(body, gap) for gap in GAPS)
    blocks.append("""  wide-close:
    - include: container-close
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
