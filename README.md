# Carve for Sublime Text

[![CI](https://img.shields.io/github/actions/workflow/status/markup-carve/sublime-carve/ci.yml?branch=main&label=CI)](https://github.com/markup-carve/sublime-carve/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/markup-carve/sublime-carve)](https://github.com/markup-carve/sublime-carve/releases/latest)
[![Package Control](https://img.shields.io/packagecontrol/dt/Carve)](https://packagecontrol.io/packages/Carve)
[![License](https://img.shields.io/github/license/markup-carve/sublime-carve)](LICENSE)

Carve syntax support for Sublime Text 4 build 4050 or later. The package uses the maintained Carve TextMate grammar. See the [Carve documentation](https://markup-carve.github.io/carve/) for the markup language.

## Features

- Highlighting for `.crv` files and embedded fence languages. The syntax reads Carve 0.2 source.
- Formatting, import, and navigation commands.

### Very wide colon fences

Sublime compares a closing fence with its opener without a width cap. For figure highlighting, a sibling at or below the shortest enclosing width starts with its own exact width after an arbitrarily wide child.

Sublime requires fixed-width lookbehind. Inside a child more than 1,024 colons wider than the shortest enclosing fence, the grammar can underestimate that minimum as 17. If overlong children and narrower siblings alternate twice under one parent without an equal-width or split opener to reset the stack, the second narrower sibling can also be affected at 1,042 colons or more. In those cases a short anonymous fence can make a nested figure look like a new figure group.

## Install

In Package Control, run **Install Package** and select **Carve**.

## Usage

Open a `.crv` file; Sublime selects the Carve syntax automatically.

The render builds and the import command need the Carve 0.2 command line (`npm install -g @markup-carve/carve`). They do not work with a 0.1 `carve`.

The Lint build runs `carve lint`. Style rules are off by default since Carve 0.2.3; turn them on with `carve_lint_rules`, for example `{"plus-attach": "on"}` (see [Lint rules](docs/guide.md#lint-rules)).

## Documentation

- [Carve documentation](https://markup-carve.github.io/carve/)
- [Setup and full guide](docs/guide.md)
- [Documentation index](docs/README.md)
