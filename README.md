![subedit. Your house style, enforced on every sentence your agents write.](docs/assets/cover.svg)

<p align="center">
  <a href="https://github.com/mroops0111/subedit/actions/workflows/ci.yml"><img src="https://github.com/mroops0111/subedit/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://pypi.org/project/subedit/"><img src="https://img.shields.io/pypi/v/subedit.svg" alt="PyPI version"></a>
  <a href="https://pepy.tech/projects/subedit"><img src="https://static.pepy.tech/badge/subedit/month" alt="PyPI downloads"></a>
  <a href="https://pypi.org/project/subedit/"><img src="https://img.shields.io/pypi/pyversions/subedit.svg" alt="Python versions"></a>
  <a href="#agent-integration"><img src="https://img.shields.io/badge/Claude%20Code-plugin-d97757" alt="Claude Code plugin"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-yellow.svg" alt="License: MIT"></a>
</p>

Linters keep an agent's code in shape. Almost nothing does the same for its sentences. `subedit` is a subeditor for AI agents. It checks every sentence an agent writes into your repository, autofixes the layout without a word, and hands back to the model only what needs rewriting, with the fix stated. [Surfaces](#surfaces) lists the kinds of text it reads, comments, Markdown, and commit messages.

- **Built for Agents**: a hook for Claude Code and Codex checks what an agent writes, each file it edits and each commit it makes, as it lands.
- **Silent Autofix, Stated Rewrites**: layout and spacing are autofixed without a message, and only a finding that needs the sentence's meaning goes back, with its fix stated.
- **Sentence-Aware Layout**: a comment and a commit message body break only at a comma that ends a clause, and a Markdown paragraph stays on one line.
- **Never Touches Code**: tree-sitter finds the prose, so code, string literals, and commented-out code are left as they are.
- **One Report, Three Engines**: native layout and structure rules, a bundled Vale style, and AutoCorrect share one config and one report.

---

## Example

An editor wraps a comment at whatever column it reaches, so sentences break mid clause.

```python
def reflow(comment: Comment, width: int) -> Comment:
    # A sentence that fits the width stays on one line of the comment, and a longer
    # one breaks only at a comma that ends a clause.
    return comment.reflow(width)
```

`subedit fix --write` autofixes the layout and says nothing. The sentence is too long for one line, so it breaks at the comma where its first clause ends.

```python
def reflow(comment: Comment, width: int) -> Comment:
    # A sentence that fits the width stays on one line of the comment,
    # and a longer one breaks only at a comma that ends a clause.
    return comment.reflow(width)
```

<details>
<summary><b>Markdown and Commit Messages</b>: the same command on the other surfaces</summary>

<br>

Markdown has no column limit, yet an agent often wraps a paragraph by hand, and GitHub, Notion, and Heptabase may show each of those newlines as a break.

```markdown
## cache layout

The cache keeps one entry per file,
and drops it when the file changes.
```

The same command joins the paragraph into one line and puts the heading in Title Case, again without a word.

```markdown
## Cache Layout

The cache keeps one entry per file, and drops it when the file changes.
```

A commit message is wrapped at a fixed column the same way, and its subject drifts from git's convention.

```text
add the cache layer.
The cache keeps one entry per file and drops it when the file
changes, so a second run reads only what moved.
```

The same command gives the subject a capital and no period, parts it from the body with a blank line, and breaks the body at its clause comma.

```text
Add the cache layer

The cache keeps one entry per file and drops it when the file changes,
so a second run reads only what moved.
```

</details>

A sentence in a comment that runs past the width with no comma has nowhere legal to break, and only its author knows where the meaning divides, so it goes back to the agent that wrote it.

```text
1 finding needs rewriting in src/cache.py.
Each states the fix. Apply it in place, do not add a suppression comment.

line 2  [unbreakable-sentence]
  This sentence runs to 116 characters against a budget of 114 characters and contains no comma, so there is no legal place to break it. Add a comma at a clause boundary, or split it into two sentences.
```

## Getting Started

`subedit` runs inside an AI agent as a plugin, and on its own from the command line.

### Claude Code Plugin

The plugin needs only [uv](https://docs.astral.sh/uv/). It runs `subedit` from PyPI with Vale included, and warms that environment when a session starts.

```text
/plugin marketplace add mroops0111/subedit
/plugin install subedit@mroops
```

The hook then acts in every project that opts in with a `subedit.toml`, which may be empty. [Agent Integration](#agent-integration) covers Codex and registering the hook by hand.

### Command Line

The command line tool needs Python 3.11 or newer, and installs from PyPI.

```bash
uv tool install 'subedit[vale]'   # recommended, fetches Vale for you
uv tool install subedit           # without Vale, the native rules and AutoCorrect still run
```

`pipx install subedit` and `pip install subedit` work as well. To try it without installing, prefix any command with `uvx`. With Vale, the first `check` or `fix` also fetches the grammars Vale reads each language with, unless the repository has its own `.vale.ini`.

### Quick Start

`check` and `fix` read files or directories, or a draft on stdin, and `--since` narrows either to the prose changed since a start. A directory walk skips dotted and vendor directories such as `.venv` and `node_modules`.

| Command | What It Does |
| --- | --- |
| `subedit check src/` | Reports every finding |
| `subedit check src/ --output=actionable` | Reports only the findings that need rewriting |
| `subedit check src/ --output=json` | Reports every finding as JSON, for other tools |
| `subedit check src/ --since HEAD` | Reports the findings in prose changed since the last commit |
| `subedit check - --stdin-filename issue.md` | Checks a draft read from stdin, as the file it names |
| `subedit check src/ --commits 20` | Also checks the messages of the last 20 commits |
| `subedit fix src/` | Shows the autofixes as a diff |
| `subedit fix src/ --write` | Applies the autofixes in place |
| `subedit fix src/ --write --since HEAD` | Applies the autofixes to prose changed since the last commit |
| `subedit fix - --stdin-filename issue.md` | Prints a draft from stdin with its autofixes, and its findings on stderr |
| `subedit stats src/` | Measures each surface's lengths and widths, and what each rule's counts limit, beside the values set now |
| `subedit stats . --commits 200 --output=json` | Also measures the last 200 commit messages, as JSON, for other tools |
| `subedit rules` | Lists every native rule with the surfaces it reads, its fix kind, and its default level |
| `subedit install-git-hooks` | Installs git hooks that lay out the prose a commit changes and its message |

To adopt `subedit`, add an empty `subedit.toml` at the project root, run `fix --write` once, and read what `check` still reports. `check` exits 1 on any `error` finding, and `fix` exits 1 while an `error` rewrite remains, so both drop into CI, and [Git Hooks](#git-hooks) runs them on each commit. `--no-delegate` skips Vale and AutoCorrect.

<details>
<summary><b>Changed Prose</b>: only what you wrote, since a commit or a file</summary>

<br>

In a repository with text of its own, read only your change. `--since` names where it began, a git revision or a file, and reads only the comment groups and paragraphs changed since then, whole, since a layout fix reads them whole.

- **A Revision**: `HEAD` for what is not yet committed, or `origin/master...` for a branch since it left `origin/master`. Before the first commit, `HEAD` reads everything as new.
- **A File**: `./old.md`, with no git, such as a draft on stdin read since the page it will replace.
- **Both**: a name that is both, such as a file called `HEAD`, is refused. Write `./HEAD` for the file, or `HEAD^0` for the commit.

</details>

<details>
<summary><b>Drafts</b>: text read from stdin, such as an issue body</summary>

<br>

A draft that never lands in a file, such as an issue body or a Notion page, reaches subedit on stdin. `--stdin-filename` names the file it stands for, which picks its surface and the config found from it, so `gh issue create --body-file` can take the fixed text straight from `subedit fix -`. A commit message named as `.git/COMMIT_EDITMSG` is read as git hands it to the editor, ending at the first `#` line. One already committed, which git has cleaned, is named `.git/COMMITTED_MSG`, so a heading in its body is read too:

```sh
git log -1 --format=%B | subedit fix - --stdin-filename .git/COMMITTED_MSG
```

</details>

<details>
<summary><b>CI Workflow</b>: a GitHub Actions job on each pull request</summary>

<br>

```yaml
# .github/workflows/prose.yml
jobs:
  subedit:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: astral-sh/setup-uv@v6
      - run: uvx --from 'subedit[vale]' subedit check src/ --since "origin/${{ github.base_ref }}..."
```

</details>

## Background

A subeditor is the editor at a newspaper who makes every article follow the paper's style guide. `subedit` does that for the text AI agents write in your repository.

Agents write a lot of comments, docs, and commit messages, and rarely go back to check them. Code formatters skip prose, and prose linters don't understand source files or git, so three kinds of problems slip through:

- **Layout**: comments and commit messages are wrapped at a fixed column, and Markdown paragraphs by hand, so sentences break in the middle of a phrase.
- **Form**: a public function gets a plain comment instead of a docstring, a heading asks a question, and a commit subject runs past what `git log` shows.
- **Wording**: change history and ticket numbers end up in comments and go out of date, and punctuation drifts from the house style.

Telling the agent isn't enough. Even with a style guide or a skill, agents get layout rules wrong and forget them as the conversation grows. A tool that checks every edit doesn't forget, and by fixing what it can itself, it keeps fifty layout complaints out of the agent's context.

## Design

Every finding says who can resolve it, and the whole design turns on that answer.

### Fix Kinds

A rule declares one of three fix kinds, which decides what changes and who makes the change.

| Kind | What Changes | Resolved By | Example |
| --- | --- | --- | --- |
| `TARGETED` | A few characters, in place | The tool, silently | A missing space between CJK and Latin text |
| `REFLOW` | Where lines break | The tool, silently | A sentence broken mid clause |
| `REWRITE` | The wording itself | The author | A sentence too long to break anywhere legal |

Targeted and reflow fixes are autofixes, applied without a message. Only a rewrite reaches the author, because changing the wording needs the sentence's meaning.

### Severity

A level decides whether a rewrite blocks. Every rule has a default, and every rule can be moved between levels or switched off.

| Level | `check` and `fix` | Agent Hook |
| --- | --- | --- |
| `error` | Fails with exit code 1 | Blocks the edit and sends the message to the model |
| `warning` | Shows the message as advice | Sends the message as context, without blocking |
| `off` | Skips the rule | Skips the rule |

Judgment rules, such as a long block or a date in a comment, default to `warning`.

### Layout Model

Reflow works on sentences rather than lines, so the result reads the way the author would have broken it.

- **One Line When It Fits**: a sentence that fits takes one line, and a wrapped one that ends in a period and would fit is joined.
- **Fewest Lines**: sentences that fit together share a line, filled before the next begins, and the author's grouping stays when it takes no more lines.
- **Terse Notes**: lines that never end a sentence, such as `# TODO` notes written with no period, read as one note a line and stay as written while they fit, and the author is asked, as a warning, whether they are one sentence missing its period. Notes that end in a period share lines as sentences do.
- **Clause Commas Only**: a longer sentence breaks only at a comma that ends a clause, never inside brackets or a code span, and preferably not inside a list.
- **No Short Lines**: no break leaves a line shorter than the `line-too-short` floor, 24 characters by default.
- **Verbatim Blocks**: code examples, docstring sections, and JSDoc tags are left as written, though AutoCorrect still corrects the text of each section's entries.
- **Markdown Paragraphs**: Markdown has no column limit, so a paragraph takes one source line, and a hand-wrapped one is joined.

### Pipeline

A file takes the same path through `subedit` whether the CLI or the agent hook started it.

![subedit pipeline. An author or agent edits or commits, and the CLI, the agent hook, or a git hook runs subedit, which reads subedit.toml for its rules, surfaces, and opt-in. subedit parses every surface's prose, lints it with its own rules, Vale, and AutoCorrect, then triages each finding by fix kind and level. An autofix is written back silently, and a rewrite is sent back to the author with its fix stated.](docs/assets/pipeline.svg)

<details>
<summary><b>Steps</b>: what each stage does</summary>

<br>

1. **Resolve**: the closest `subedit.toml`, or `[tool.subedit]` in `pyproject.toml`, gives the rules and the width.
2. **Parse**: each surface's parser finds the prose, such as comments and docstrings, headings and paragraphs, or a commit's subject and body, and maps where code sits. A Markdown code block is read as its own language when the project sets `code-blocks` for Markdown.
3. **Lint**: each native rule reads its own surface, and a Vale or AutoCorrect finding is kept only inside prose.
4. **Autofix**: targeted edits, then reflow, rerun until nothing mechanical is left, for up to ten rounds.
5. **Report**: what remains is a rewrite, reported as a blocking error or as advice.

</details>

### Architecture

The package follows a layered design, so a new surface, language, rule, or delegated tool is one class behind an existing port.

<details>
<summary><b>Layers</b>: what each layer holds, and how to extend it</summary>

<br>

![subedit layers. presentation holds the CLI, the agent hook, and the reports, and calls application, which holds the Linter, the Fixer, the report aggregator, and the corpus meter. application uses domain, which holds the models of each surface, the rules, and the ports. infrastructure holds a parser for each surface, the config source, the git adapter, and the Vale and AutoCorrect adapters. presentation wires infrastructure in, and infrastructure implements the domain ports.](docs/assets/layers.svg)

Rules never see a syntax tree. A parser turns the file into prose units, such as a comment group with the symbol it documents, a Markdown paragraph, or a commit subject, and each rule reads the units of its own surface. A new surface is a `ProseUnit` with its `SourceParser`, and text an agent writes through the shell, as `git commit` does, reaches the hook through a `ShellCommandReader`. A new language is a `LanguageProfile`, a format whose only prose is its line comments is one more `CommentOnlyProfile`, and a new agent is an `AgentHarness`. Reflow hands each sentence down a chain of `PlacementHandler`s, so a new way to choose where a sentence goes is one more handler.

</details>

## Reference

### Agent Integration

`subedit-hook` checks what an agent writes, on every surface alike, in a project that opts in with a `subedit.toml` or a `[tool.subedit]` table. Elsewhere it exits 0 and changes nothing.

- **Edits**: after each file the agent edits, the hook applies the autofixes in place, and exits 2 only when a sentence needs rewriting, which hands the message back to the model. In a git repository it reads only the prose changed since the last commit, as `--since HEAD` does.
- **Commits**: after a `git commit`, the hook hands the laid out message back, since amending history is the agent's call, for a commit not yet pushed.
- **Warnings**: a warning reaches the model as context beside the tool result, without blocking.
- **Sessions**: a session in a repository whose [git hooks](#git-hooks) do not run subedit hears once that `subedit install-git-hooks` would add them, and the agent runs it only if you agree.

#### Claude Code

The [plugin](#claude-code-plugin) registers the hook for you. It also ships the `subedit:rewrites` skill, which gives the model the criteria for every finding a tool cannot fix, such as when a spec identifier stays and a ticket number goes, and for what no pattern catches, such as a comment that restates the code. Criteria in your `CLAUDE.md`, `AGENTS.md`, or a skill of your own come first. The `subedit:drafts` skill has the model pipe text the hook never reads, such as a pull request body, through `subedit fix -` before it is posted. The `subedit:settings` skill sets a project up, measuring what its repository already writes with `subedit stats`, then settling each limit, convention, and level with you, one category at a time.

<details>
<summary><b>Manual Hook Registration</b>: without the plugin</summary>

<br>

With `subedit` installed as a tool, add this to `.claude/settings.json`.

```json
{
  "hooks": {
    "PostToolUse": [
      {
        "matcher": "Edit|Write|MultiEdit|NotebookEdit|Bash",
        "hooks": [{ "type": "command", "command": "subedit-hook" }]
      }
    ],
    "SessionStart": [{ "hooks": [{ "type": "command", "command": "subedit-hook" }] }]
  }
}
```

</details>

#### Codex

Codex runs the same hook, registered in `~/.codex/hooks.json`.

<details>
<summary><b>Hook Registration</b>: the entries to add</summary>

<br>

```json
{
  "hooks": {
    "PostToolUse": [{ "command": "subedit-hook" }],
    "SessionStart": [{ "command": "subedit-hook" }]
  }
}
```

</details>

Registering the hook with both agents is fine, since each payload identifies its sender and anything else exits 0 untouched. `subedit-hook --help` prints the payload shapes it accepts.

### Git Hooks

Text written outside an agent, by a person or another tool, is checked when it is committed. `subedit install-git-hooks` installs two git hooks, and leaves a hook another tool holds alone.

- **pre-commit**: lays out the prose the staged files changed since the last commit, on every surface, and stops the commit until the laid out files are staged again, or on what needs rewriting.
- **commit-msg**: lays out the commit message in place, and stops the commit on what needs rewriting.

Both run `subedit fix --write`, on the staged files with `--since HEAD` and on the message file git names. A project on [pre-commit](https://pre-commit.com) lists them as entries instead, which `subedit install-git-hooks` prints for it.

<details>
<summary><b>pre-commit</b>: the entries to add</summary>

<br>

```yaml
repos:
  - repo: https://github.com/mroops0111/subedit
    rev: v0.6.1
    hooks:
      - id: subedit
      - id: subedit-commit-msg
```

`pre-commit install --hook-type pre-commit --hook-type commit-msg` then enables them.

</details>

### Configuration

Settings come from `subedit.toml`, or from `[tool.subedit]` in `pyproject.toml`, whichever sits closest above the file being checked. Without either, `check` and `fix` run with the defaults. A config with a misspelled key, level, or option stops subedit with an error that names the file and the key, so a typo never leaves a project on defaults it did not choose.

A rule takes one of two forms, depending on whether it has options to set.

- **Level Only**: a string, `"error"`, `"warning"`, or `"off"`. Every rule takes this form, including the delegated Vale and AutoCorrect rules.
- **Level and Options**: a `[rules.<name>]` table, holding `severity` and the rule's options. Leave out `severity` to keep the default level. The [rule reference](docs/rules.md) lists each rule's options with their defaults.

Every surface is read once a project adopts subedit, and each is set the same way. The surfaces are `comments`, `markdown`, and `commit-messages`, and the [rule reference](docs/rules.md) names the surfaces each rule reads.

- **Every Surface**: `[rules]` sets a rule on each surface it reads, such as `mid-clause-break` on comments and commit messages.
- **One Surface**: a `[surfaces.<name>]` table sets one surface apart, with the settings below and a `rules` table laid over `[rules]`. A surface's entry for a rule replaces the project's, except that a table's options join those of the project's table.
- **Off**: a surface is switched off as a rule is, with `"off"` under `[surfaces]`, and nothing reads it then.
- **Code Blocks**: a Markdown code block follows the surface of its language, so a Python block follows `comments`.

```toml
[subedit]
line-width = 100
exclude = ["tests/fixtures/**"]

[rules]
mid-clause-break = "warning"
"subedit.DateRef" = "off"

[rules.comment-too-long]
severity = "error"
max-plain-lines = 3

[surfaces]
commit-messages = "off"

[surfaces.markdown]
code-blocks = true

[surfaces.markdown.rules]
heading-title-case = { style = "chicago", exceptions = ["npm"] }
```

In `pyproject.toml`, the same keys sit under `[tool.subedit]`, `[tool.subedit.rules]`, `[tool.subedit.rules.<name>]`, `[tool.subedit.surfaces]`, `[tool.subedit.surfaces.<name>]`, and `[tool.subedit.templates.<name>]`.

<details>
<summary><b>Settings</b>: the width, excluded paths, abbreviations, the prose language, and what each surface sets</summary>

<br>

`[subedit]` holds the settings for every surface.

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `line-width` | Integer | Each surface's own, below | The column a line laid out against a width must fit, counting indent and delimiter |
| `exclude` | List of globs | `[]` | Paths a directory walk skips, relative to the config file, as [Templates](#templates) reads a glob |
| `abbreviations` | List of strings | `[]` | Abbreviations whose period ends no sentence, each written with its period and its case, such as `"Dept."` |
| `prose-language` | A BCP 47 tag, such as `en` or `ja` | None | The language the prose is written in, which `foreign-language-sentence` checks |

`[surfaces.<name>]` holds the settings for one surface, over those for every surface.

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `line-width` | Integer | The surface's own, below | The width for this surface alone |
| `prose-language` | A BCP 47 tag, such as `en` or `ja` | The project's | The language this surface's prose is written in |
| `code-blocks` | Boolean | `false` | Whether the code blocks this surface holds are read, each as a file of its language, which only Markdown holds |
| `rules` | Table | `{}` | Rules set for this surface alone, laid over `[rules]` |

A surface's own width applies unless the project sets one. A width chosen for code, as `[subedit] line-width` is, leaves a commit message at git's width, so only `[surfaces.commit-messages]` changes that.

| Surface | Own Width |
| --- | --- |
| `comments` | The formatter's, `line-length` for ruff or black, `printWidth` for Prettier, or `lineWidth` for Biome, else 120 |
| `markdown` | None, since a paragraph takes one source line |
| `commit-messages` | 72, git's convention |

</details>

#### Templates

A project shapes each kind of Markdown document it keeps, such as a decision record or a release note, with a template under `[templates.<name>]`. The template binds to the files its `paths` match, relative to the config file, and lists the sections each holds in order. A file that two templates match stops subedit with an error, so each file has one shape.

A glob reads a path as a `.gitignore` file does. A `*` or a `?` stays inside one folder, and `**` spans any number of them. A glob with no slash, such as `*.md`, names a file at any depth, and one that opens with a slash, such as `/README.md`, only at the root. A glob that names a folder takes in every file the folder holds, and one that ends in a slash names a folder only. So `docs/*.md` leaves out `docs/adr/0001.md`, which `docs/**/*.md` and `docs/adr/` take in.

```toml
[templates.adr]
paths = ["docs/adr/*.md"]
sections = [
  { title = "Context", hint = "Say what forces the decision." },
  { title = "Decision", sections = [
      { title = "Options Considered", optional = true, content = ["table"] },
  ] },
  { title = "Consequences", content = ["list"] },
  { title = "Links", optional = true, lead = false },
]
```

By default the first level 1 heading titles the document, so a template's sections are level 2 headings, and the sections nested under one sit a level below it. A template that sets `level = 1` holds its sections at level 1 instead, and a document bound to it needs no title. A `title` in front matter counts as the document's title too. Each section takes the keys below.

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `title` | String | Required | The heading's text, matched whatever its case |
| `optional` | Boolean | `false` | Whether the document may leave the section out |
| `hint` | String | None | What the section holds, which a finding on the missing section passes on |
| `content` | List of `paragraph`, `list`, `table`, `code`, `quote`, or `image` | `[]` | The blocks the section holds before its first subsection, in any order |
| `lead` | Boolean | `true` | Whether the section opens with a sentence, as `missing-lead-sentence` asks, or may open straight into a block |
| `sections` | List of sections | `[]` | The subsections in order, which a section listing none leaves free |
| `strict` | Boolean | `true` | Whether the subsections listed are the only ones the section may hold, or others may sit among them |

A template takes `strict` too, for its own sections. Set to `false`, the sections it lists stay required and in order, and a document may add others among them, as an architecture page adds its own before a fixed Design Decisions section.

The [rule reference](docs/rules.md#templates) lists the rules that check a document against its template, which every project sets as it sets any rule.

### Rules

`subedit` ships 31 native rules, a bundled Vale style of 5 rules, and AutoCorrect. Every rule is set by name under `[rules]` to `"error"`, `"warning"`, or `"off"`, or for one surface under `[surfaces.<name>.rules]`, and its fix kind follows [Fix Kinds](#fix-kinds).

The surfaces share one house style, and differ where their forms differ. A comment and a commit message are laid out against a width, while Markdown has none and is built from paragraphs and headings. A comment sits beside the code it explains, and a commit message tells a change.

<details>
<summary><b>Concerns</b>: what each surface is held to</summary>

<br>

| Concern | `comments` | `markdown` | `commit-messages` | Rules |
| --- | --- | --- | --- | --- |
| Punctuation | No mid-sentence colon, semicolon, dash, or arrow | Same | Same | [Style](docs/rules.md#style), [Wording](docs/rules.md#wording) |
| Parentheses | Half-width, spaced outside, flush inside | Same | Same | [Style](docs/rules.md#style) |
| List Labels | Title Case, and bold only in docstrings and JSDoc | Title Case and bold | Title Case | [Style](docs/rules.md#style) |
| Word Choice | The house verb for *include*, and no *not A, but B* framing | Same | Same | [Style](docs/rules.md#style) |
| CJK Spacing | A space between CJK and Latin text | Same | Same | [Spacing](docs/rules.md#spacing) |
| Line Breaks | Within the width, only at clause commas | One source line per paragraph or list item | Within the width, only at clause commas, and a blank line under the subject | [Layout](docs/rules.md#layout) |
| Long Sentences | Rewritten when no clause comma can carry the break | Not checked, since no line breaks | Same as comments | [Sentence](docs/rules.md#sentence) |
| Structure | A docstring on each public symbol, no banner, no restated signature, and a short block | A lead sentence under each heading that opens a block, such as a list or a table | Not checked | [Structure](docs/rules.md#structure) |
| Templates | Not checked | The sections a project's template lists, in its order, each holding the blocks it asks for | Not checked | [Templates](docs/rules.md#templates) |
| Titles | None | Headings and table headers in Title Case, not bold, and a noun phrase | A subject that fits, follows the project convention, ends with no period, and gives an instruction | [Titles](docs/rules.md#titles) |
| Stale References | No change narration, ticket number, or date | Not checked, since a note may tell a history | Not checked, since a commit tells one | [Wording](docs/rules.md#wording) |

</details>

The [rule reference](docs/rules.md) lists every rule by concern, with the surfaces it reads, what it catches, its default level, and its options.

### Surfaces

A surface is a kind of text where prose lives, named in config as below. Every surface goes through the same pipeline, and each leaves alone what is not prose.

| Surface | Read From | Focus |
| --- | --- | --- |
| `comments` | The comments and doc comments of each language below | Layout, because a comment must fit a column limit |
| `markdown` | `.md` and `.markdown` files | One line per paragraph and the shape of headings, because Markdown has no column limit |
| `commit-messages` | The files git writes a message to, such as `COMMIT_EDITMSG`, and messages already committed | A subject that fits and follows the project convention, and a body laid out by clause within git's width |

<details>
<summary><b>Comments</b>: the languages read, and what is left alone</summary>

<br>

Each language is a profile that knows its comment forms, its doc comment, and what counts as public. A data format has no doc comment or public symbol, so only the rules on wording and layout apply to its comments.

| Language | Files | Doc Comment | Public Symbol |
| --- | --- | --- | --- |
| Python | `.py`, `.pyi` | Docstring, `"""` | A name without a leading underscore |
| TypeScript | `.ts`, `.mts`, `.cts`, `.tsx` | JSDoc, `/** */` | An exported symbol, and its members unless `private`, `protected`, or `#named` |
| JavaScript | `.js`, `.mjs`, `.cjs`, `.jsx` | JSDoc, `/** */` | A symbol exported with `export`, and its members unless `#named` |
| YAML | `.yml`, `.yaml` | None | None |
| JSON | `.json`, `.jsonc` | None | None |

Every language leaves alone what is not prose.

- **Commented-Out Code**: a comment line the language's own grammar reads as code, such as `// return result` or `# client.send(`, is left as written. In YAML and JSON, a setting commented out, such as `# timeout: 30` or `// "semi": false,`, is too.
- **Doc Sections**: a docstring's sections from `Args:`, `Parameters`, or `:param` onward, and a JSDoc block's tags from the first one such as `@throws` onward, are left as written. Vale still reports on the text of each entry, and AutoCorrect still corrects it, while a block set apart under an entry stays code. A JSDoc block keeps its frame when reflowed.
- **Directives**: a directive such as `// eslint-disable-next-line`, `# type: ignore`, or `# yaml-language-server:` carries no prose, so nothing reads it.
- **Plain Blocks**: a plain `/* */` block is usually a license header or code switched off, so nothing reads it.
- **Code and Values**: a Vale finding is kept only inside comment prose, and AutoCorrect reads that prose alone, so a string in code or a value in YAML is never changed. A comment of its own that holds AutoCorrect's `autocorrect-disable` still turns it off, as an HTML comment does in Markdown.
- **Group Headings**: a plain comment opening a paragraph over several declarations heads them as a group, so it documents none of them.

</details>

<details>
<summary><b>Markdown</b>: what is read, and what is left alone</summary>

<br>

Markdown is read from its paragraphs, list items, headings, and the header of each table.

- **Front Matter, Code, and HTML**: front matter, code, and HTML blocks are left alone.
- **Table Cells**: a table is read only for its header, since its cells are fragments rather than sentences.
- **Code Blocks**: with `code-blocks = true` under `[surfaces.markdown]`, the comments in a fenced block are read too, when its info string names a language subedit supports, such as `python`, `ts`, or `yaml`. Each block is checked as a file of that language would be, by Vale and AutoCorrect as well, except for the rules on a whole file. A code block is often an example, so this stays off unless the project asks.

</details>

<details>
<summary><b>Commit Messages</b>: what is read, and what is left alone</summary>

<br>

A commit message is read from its subject and its body. The body breaks between clauses within 72 characters rather than filling each line, which git's convention allows, since it sets a limit on a line rather than a fill.

- **Trailers**: the last paragraph, when every line is a trailer such as `Co-authored-by:` or `Closes #105`, is left alone.
- **Comments**: the comments git adds, from the first line opening with `#`, and the scissors line below them, are left alone.
- **Prefix**: a Conventional Commits type or a kernel subsystem before the description is kept apart from the prose.

</details>

## License

[MIT](LICENSE). The English abbreviations that end no sentence come from the [Unicode CLDR](https://cldr.unicode.org/) under the Unicode License v3, whose notice ships with the [data file](src/subedit/domain/models/cldr_sentence_suppressions.txt).
