# Changelog

All notable changes to the Carve package for Sublime Text are documented in
this file. The per-release notes Package Control shows live in `messages/`.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Releases before 0.1.8 are described on the
[releases page](https://github.com/markup-carve/sublime-carve/releases).

## [Unreleased]

## [0.2.3] - 2026-12-30

Many constructs that showed as plain text are colored, the format and render builds run the configured `carve`, and a failed render or import keeps the file it would replace.

### Fixes

- Blocks behind list markers, footnote markers and quotes get their colors: code fences, raw blocks, line blocks, divs, headings, tables, nested items and task boxes. Blocks behind several markers end at the last one (#156, #158).
- Highlight, strikethrough, superscript, subscript, math, image and link brackets, attribute values and fence titles use scopes that the stock color schemes style. They showed in the default text color (#156).
- Table rows with row attributes or a comment behind them are colored, and so are `+` continuation rows, also in quotes and list items (#156, #158).
- Inline markup, links and images no longer run across the border of a table cell, and an escaped pipe is not colored as one (#150, #155).
- A braced span such as `{=text=}` is colored when it closes up to five lines further down, and the title of a link definition is colored as a whole (#158).
- An attribute block is colored only where it attaches to something. In `text {.c}` it is text (#158).
- A backtick without a partner in its paragraph is text (#150).
- A figure opener inside very wide divs keeps its place in the figure group, also beside wider and narrower siblings (#143, #144, #147, #148).
- Formatting with an empty or invalid `carve_binary` is refused. Before, it could run another program over the buffer (#149).
- Importing over an existing `.crv` file replaces it in one step, also behind a symlink, so a full disk keeps the old file. Messages from the import are shown (#149, #155).
- "Render HTML to file" replaces the old file only after the render succeeded. Canceling it leaves no temporary file (#151, #158).
- With `carve_lint_include_root` set to `false`, the Lint builds no longer follow includes. Lint Project opens the right file for a finding in an included file (#152).
- **Carve: Go to Cross-Reference Target** finds the heading that Carve links, also with punctuation, accents, repeated ids, and in quotes and list items (#153, #155).

### Improvements

- Every build uses `carve_binary`, and a value in the project settings takes effect (#151).
- The `tabs` completion inserts the quoted title that the extension needs, and `caution` and `important` are labeled as divs (#150).
- The package no longer ships its test files and generators, which cuts the download (#159).
- The Lint, render and import commands are tested with Carve 0.2.4 (#159).

## [0.2.2] - 2026-12-19

The syntax reads the Carve 0.2.3 opener attributes and keeps colon closers inside their containers, and the Lint builds can turn lint rules on or off.

### Fixes

- `::: mybox {#id}`, `::: {.x}` and a named div followed by further words open a div again, and a sigil div opens with words behind its sigil. `::: figure {#f}` opens a figure group, and a figure opener directly inside a group is a plain div (#130).
- A longer colon run closes a div or figure group, and a colon run inside a fenced code block stays code instead of closing the div around it (#137).
- A figure opener nested in another container inside a figure group is a plain div, also when the enclosing divs are wide and a short anonymous colon run stands between them, as long as each wide div is at most 32 colons longer than the shortest one around it (#137, #139, #141).

### Improvements

- Color the attribute block that ends a code fence or div opener, as Carve 0.2.3 defines it: only a valid run at the end of the line, after the title and label (#130).
- New setting `carve_lint_rules` turns lint rules on or off for the Lint builds through `carve lint --rules`. Carve 0.2.3 makes the style rules opt-in (#135).

## [0.2.1] - 2026-12-12

### Fixes

- Highlight the exact Carve 0.2.1 arrow and comparison runs without coloring prefixes of longer operators (#127).
- Continue tab-indented headings by visual column, including mixed tab and space indentation (#124).
- Keep the smart dash highlighted after a greater-than sign (#129).

## [0.2.0] - 2026-12-04

The syntax reads Carve 0.2.

### Breaking

- Replace the 0.1 syntax and its test cases with the Carve 0.2 syntax under the usual `Carve` name and `.crv` extension. Remove 0.1 Package Control upgrade messages (#96, #98, #99).
- `+` is text, breaks are star runs only, fences are backticks only, and bare underline, strike and highlight, the substitution, glued alignment and GFM separator rows are no longer highlighted: Carve 0.2 reads them as text (#96).
- The render builds run `carve render` and the import command runs `carve import`, the Carve 0.2 commands. A 0.1 CLI no longer works for them (#119).

### Fixes

- An uppercase letter or roman dot marker with one space stays text, so `J. R. R. Tolkien` at the start of a paragraph is no list item (#97).
- Lint build findings from the Carve 0.2 CLI are clickable again: the build matches its `path:line:col:` output (#101).
- **Carve: Go to Cross-Reference Target** finds `=` headings (#119).

### Improvements

- A typed metadata block after line 1 is highlighted when a blank line or attribute lines stand directly above it (#111).
- Mention and tag names follow the 0.2 word-edge rule, headings and captions continue on their indented lines, and link and abbreviation definitions keep their indented tail lines (#111).
- Snippet definitions (`{$name}: value`) and uses (`{{ $name }}`) are highlighted (#117).
- Leaf extension lines (`::youtube[ID]{width=640}`) and glued div names (`:::note`) are highlighted (#118).

**Full Changelog**: https://github.com/markup-carve/sublime-carve/compare/0.1.13...0.2.0

## [0.1.13] - 2026-11-12

### Improvements

- The syntax follows the Carve 0.1.14 readings: a first-line `---` without a
  closer is front matter to the end of the document; braced cell alignment
  (`|={>}`, `|{<^}`, `|{> .num}`) is scoped as table alignment, and the
  deprecated glued `|=>` prefix still is; a letter or roman dot marker needs
  two spaces; `- - -` and `* * *` are thematic breaks; mention and tag names
  need an ASCII letter; `->`, `<-`, `<->`, `(c)` and `(r)` are text; and the
  `=` of `!=`, `<=` and `>=` neither opens nor closes a highlight (#92).

## [0.1.12] - 2026-10-23

### Improvements

- The Lint build follows `{{ path }}` includes: it passes `--include-root`
  (the deepest project folder holding the file, else the file's directory),
  and findings in included files are clickable and show their include chain.
  The new `carve_lint_include_root` setting picks the root or turns this off.
  Needs carve-js 0.1.13 or carve-rs 0.1.11; an older `carve` lints as before
  with a one-line notice (#87).
- The Lint build runs the CLI set in `carve_binary`, like the format and
  import commands (#87).
- The Lint Project build follows includes too, with the folder being linted
  as the include root, and also runs `carve_binary` (#89).

## [0.1.11] - 2026-10-23

### Breaking

- Sublime Text 4, build 4050 or later, is required. The continuation-marker
  rule reads the line below a lone `+`, which needs `branch_point`/`fail`
  from build 4050. On Sublime Text 3, keep Carve 0.1.10 (#77).

### Fixed

- A lone `+` is a continuation marker only when the next line attaches at the
  open item's, description's, footnote's or quote's column. Before a blank
  line, a sibling item or at the item's content column it is text (#77).
- Glued quote prefixes `>+`, `>>+`, `> >+` and `>> +` are text, not quote
  lines or markers; `> +` and `> > +` stay markers (#77, #78).
- A colon line with no term above it is text, in a quote or out of it (#77).
- A quoted item's `+` is scoped after blank quote lines and two or three
  quotes deep (#80).
- A quote's first-line `+` followed by an indented quote line stays text (#83).
- An indented `> +` outside a list item is text, since that line opens no
  quote (#84).
- A first-block `+` after a quoted chain such as `> - > +` is text when a list
  or a blank line follows, and a `+` at column 0 below an item's indented
  quote is read at the item's column, so a list next leaves it text (#85).
- A top-level indented `>` line is paragraph text, and so is a `+` below it.
  Under a footnote, an indented `> +` is a marker when a block follows at the
  quote's column (#86).
- The **Lint Project** build works on Windows (#79, #81).

### Added

- `csv` and `tsv` fence bodies are highlighted: separators, quoted and
  unquoted fields, doubled quotes and the header row (#75, #76).

## [0.1.10] - 2026-10-15

### Fixed

- Front matter with no closing `---` ends at the first line no YAML mapping
  starts, instead of the rest of the document turning into YAML (#73).
- An inline note ends at the end of its paragraph, so an unclosed `^[` no
  longer runs to the next `]` anywhere in the document (#73).
- A stray `{` mid-line opens no attribute block without its `}` on the line (#73).
- A list marker or `^ ` line after a paragraph is prose, a marker after a list
  item's lazy continuation still opens the next item, and a `^ ` line after a
  heading or after a paragraph and a blank line is no caption (#73).
- Headings, list markers, definitions, tables and container fences are scoped
  inside `> ` quotes, and a quoted fence keeps its body as code until its
  closer or the end of the quote (#73).
- A colon container's closer ends a fence or other block left open inside it (#73).
- Bold and strikethrough need a word boundary outside their delimiters
  (`2*3*4`, `a~b~c` stay text) (#73).
- Every ASCII punctuation character escapes (`\$`, `\"`, `\&`, `\:`, `\;`,
  `\?` were missing), `==x==` is no longer highlighted, `-->` and `==>` are
  typography and `=>` is not (#73).
- A `|` line needs its closing pipe to be a table row (#73).
- An unpartnered backtick run is code to the end of its paragraph, and a span
  may close on a later line of it (#73).
- A line of unclosed brackets is no longer quadratic: link labels nest three
  deep instead of recursing, and a label stops at a bare `[` (#73).

## [0.1.9] - 2026-10-14

### Fixed

- A `^ text` line before the first block remains prose (#70).
- A ```` ```c++ ```` fence is highlighted as C++, and ```` ```c# ```` as C#.
  Both were highlighted as C, with `++` or `#` shown as the fence header (#67).
- A language word only matches as a whole info-string token: ```` ```python-x ````
  is no longer highlighted as Python (#67).

### Added

- More fence languages are highlighted: `bibtex`/`bib`, `d`, `erb`, `haml`,
  `objcpp`/`objective-cpp`, and new aliases for existing languages (`c#`,
  `objective-c`, `h`, `hpp`, `mjs`, `cjs`, `mts`, `cts`, `py3`, `jsonc`,
  `json5`, `htm`, `xhtml`, `svg`, `xsd`, `xsl`, `xslt`, `cljs`, `edn`,
  `gradle`, `cmd`). The list now comes from the fence-language table shared
  by every Carve editor grammar (#67).
- A fence's language word matches in any case, so ```` ```Python ```` embeds
  Python (#67).

## [0.1.8] - 2026-10-08

### Fixed

- **Carve: Go to Cross-Reference Target** jumps to a heading only when its id
  matches the reference's own case. Its lowercased fallback sent `</#plan>` to
  a heading written `{#Plan}`; names compare case exactly from Carve 0.1.8, so
  the command reports that there is no heading with that id instead. The README
  row that described case-insensitive resolution is updated to match (#62).
