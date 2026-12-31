# Carve 0.2 in Sublime Text

Open a `.crv` file to use the `Carve` syntax. The package highlights Carve 0.2 block and inline forms, plus the fence languages listed in [`tools/fence-languages.json`](https://github.com/markup-carve/sublime-carve/blob/main/tools/fence-languages.json).

The command palette provides formatting, importing, and navigation to cross-reference targets. Linting is the default build (Tools > Build), and its variants lint the project, format, and render to HTML or an ANSI preview. Set `carve_binary` in `Carve.sublime-settings` when the `carve` executable is outside `PATH`. The render builds (`carve render`) and the import command (`carve import`) need a Carve 0.2 CLI. The lint commands can follow includes from the project folder when `carve_lint_include_root` is enabled.

## Lint rules

Since Carve 0.2.3 eight style rules are off by default: `block-opener-overindented`, `fence-closer-indented`, `figure-group-single-panel`, `heading-marker-mixed`, `list-item-block-overindented`, `plus-attach`, `slash-emphasis-across-lines` and `table-column-arity`. Turn rules on or off for the Lint and Lint Project builds with `carve_lint_rules`, either in your `Packages/User/Carve.sublime-settings` (Preferences > Settings - Syntax Specific with a `.crv` file open) or in the `settings` of a project file, which wins:

```json
{
	"carve_lint_rules": {
		"slash-emphasis-across-lines": "on",
		"table-row-cell-count": "off"
	}
}
```

The builds pass the map to `carve lint --rules`. Keys are rule ids and values are `"on"` or `"off"`. An empty map passes no flag. A value that is not such a map is ignored, and the build panel says so. A rule id the CLI does not know stops the lint with `invalid rule <id>`.

The syntax tests in `syntax_test_carve.crv` check the 0.2 grammar. Use the headless Sublime syntax test runner or CI to run them.
