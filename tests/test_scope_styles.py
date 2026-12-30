"""Every scope Carve.sublime-syntax gives to visible text must be one the stock
color schemes style. Needs PyYAML, not Sublime Text.
"""
import re
import unittest
from pathlib import Path

import yaml

SYNTAX = Path(__file__).resolve().parent.parent / "Carve.sublime-syntax"

# Each is styled by at least four of the five schemes Sublime Text ships:
# Breakers, Celeste, Mariana, Monokai and Sixteen.
STYLED = """
    comment constant.character constant.language constant.numeric constant.other
    entity.name entity.other.attribute-name keyword
    markup.bold markup.deleted markup.inserted markup.italic markup.raw
    markup.underline punctuation.definition punctuation.separator string
    variable.parameter
""".split()

# These name a whole construct; the text in it is prose or has its own scope.
CONTAINER = """
    markup.caption markup.heading markup.highlight markup.list markup.other
    markup.quote markup.strikethrough markup.subscript markup.superscript
    markup.table meta
""".split()

# Snippet names; Monokai and Sixteen alone style them.
KNOWN_PLAIN = {"variable.other.snippet.carve"}

# Attribute blocks behind a snippet use are text (C2-B-237).
PLAIN_TEXT = {"snippet-use"}

GROUP = re.compile(r"\((?:\?(?P<look><?[=!])|\?(?P<plain>[:>])|\?<(?P<name>\w+)>|(?P<other>\?)|)")
BLANK = re.compile(r"\\[tnsGbAz]|\[(?: |\\[tns])+\]|[ ^$|]|\\[gk]<\w+>")
ATOM = re.compile(r"\\[pxP]\{[^}]*\}|\\.|\[\^?\]?(?:\\.|\[:\w+:\]|[^\]\\])*\]|.", re.S)
QUANTIFIER = re.compile(r"(?:[*+?]|\{\d+(?:,\d*)?\})[+?]?")


def matches(scope, selectors):
    return any(atom == s or atom.startswith(s + ".") for atom in scope.split() for s in selectors)


def styled(scope):
    return matches(scope, STYLED) or scope in KNOWN_PLAIN


def expand(pattern, variables):
    for _ in range(20):
        pattern, count = re.subn(r"\{\{(\w+)\}\}", lambda m: variables[m[1]], pattern)
        if not count:
            return pattern
    raise ValueError("variables nest too deep")


def plain_text(pattern, captures):
    """The parts of `pattern` that match visible text outside a styled capture."""
    found, stack, number, i = [], [False], 0, 0
    while i < len(pattern):
        quantifier = QUANTIFIER.match(pattern, i)
        group = GROUP.match(pattern, i)
        if quantifier and i:
            i = quantifier.end()
        elif group:
            hidden = stack[-1] or bool(group["look"])
            if group["name"] or group.group() == "(":
                number += 1
                hidden = hidden or styled(captures.get(number, ""))
            stack.append(hidden)
            i = group.end()
        elif pattern[i] == ")":
            stack.pop()
            i += 1
        elif BLANK.match(pattern, i):
            i = BLANK.match(pattern, i).end()
        else:
            atom = ATOM.match(pattern, i)
            if not stack[-1]:
                found.append(atom.group())
            i = atom.end()
    return found


def pushed_scope(rule):
    """The `meta_scope` an inline `push` lays over the match itself."""
    push = rule.get("push")
    if isinstance(push, list):
        return " ".join(item.get("meta_scope", "") for item in push if isinstance(item, dict))
    return ""


def rules(node, path=""):
    if isinstance(node, dict):
        if "match" in node:
            yield path, node
        for key, value in node.items():
            yield from rules(value, f"{path}/{key}" if key in ("push", "set") else path or key)
    elif isinstance(node, list):
        for value in node:
            yield from rules(value, path)


class ScopeStyles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        syntax = yaml.safe_load(SYNTAX.read_text(encoding="utf-8"))
        cls.variables = syntax["variables"]
        cls.rules = [
            (name, rule) for name, context in syntax["contexts"].items() for _, rule in rules(context)
        ]

    def test_every_scope_is_styled_or_names_a_container(self):
        for name, rule in self.rules:
            if styled(rule.get("scope", "")):
                continue
            for scope in {rule.get("scope"), *rule.get("captures", {}).values()} - {None}:
                with self.subTest(context=name, scope=scope):
                    self.assertTrue(styled(scope) or matches(scope, CONTAINER))

    def test_no_marker_stays_plain_in_a_scoped_match(self):
        for name, rule in self.rules:
            scope, captures = rule.get("scope", ""), rule.get("captures", {})
            if not (scope or captures) or styled(scope) or styled(captures.get(0, "")):
                continue
            if name in PLAIN_TEXT or styled(pushed_scope(rule)):
                continue
            with self.subTest(context=name, match=rule["match"]):
                pattern = expand(rule["match"], self.variables)
                self.assertEqual(plain_text(pattern, captures), [])


if __name__ == "__main__":
    unittest.main()
