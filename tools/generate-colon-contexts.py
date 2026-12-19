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
    lines.extend(["    - match: '(?=(:::+))'", f"      set: [{body}-wide, {header}]"])
    return "\n".join(lines)


def children(body: str, minimum: int, state: str) -> str:
    run = rf"^[ \t]*(?=(:{{{minimum},}}+)"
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


def render() -> str:
    blocks = [entry("group", "figure", "figure-group-container")]
    for body in ("div", "figure"):
        blocks.append(entry(body, body, "container-header"))
        blocks.extend(contexts(body, width) for width in WIDTHS)
        blocks.append(f"  {body}-wide:\n    - include: container-close\n"
                      + children(body, WIDTHS.stop, "nested-wide"))
        blocks.append(f"  {body}-nested-wide:\n    - include: container-close\n"
                      + rf"    - match: '^(?=[ \t]*:{{{WIDTHS.stop},}}[ \t]*$)'"
                      + f"\n      pop: true\n    - include: {body}-wide")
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
