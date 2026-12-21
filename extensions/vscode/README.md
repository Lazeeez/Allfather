# Allfather VS Code & Cursor Extension

Thin zero-dependency extension that registers Allfather's 9-tool local MCP server (`allfather mcp --repo <workspace> --watch`) and adds four editor commands backed by the local Allfather CLI:

- **Allfather: Locate Bug** — bug localization with calibrated confidence, call/import graph, and Git co-change intelligence.
- **Allfather: Search Code (Filters & Regex)** — `lang:`, `path:`, `-path:`, `sym:`, `calls:`, `calledby:`, `imports:`, and `/regex/`.
- **Allfather: Find References at Cursor** — comment/string-immune symbol references across Tier 1 & Tier 2 languages.
- **Allfather: Diff Impact Analysis** — blast radius, reverse callers/importers, likely forgotten co-changes, and recommended tests.

## Local Development / Sideload

1. Open `extensions/vscode` in VS Code or Cursor and press `F5`, or package with `npx @vscode/vsce package`.
2. By default the extension invokes `uvx allfather ...` (or set `allfather.command` to your local `.venv/Scripts/allfather` / `allfather` binary and `allfather.argsPrefix` to `[]`).
