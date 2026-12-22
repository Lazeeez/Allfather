# Allfather VS Code & Cursor Extension

Thin zero-dependency extension that registers Allfather's **10-tool** local MCP server (`allfather mcp --path <workspace> --watch`) and adds five editor commands backed by the local Allfather CLI:

- **Allfather: Locate Bug** — bug localization with calibrated confidence, call/import graph, and Git co-change intelligence.
- **Allfather: Search Code (Filters & Regex)** — `lang:`, `path:`, `-path:`, `sym:`, `calls:`, `calledby:`, `imports:`, and trigram-accelerated `/regex/`.
- **Allfather: Find References at Cursor** — comment/string-immune symbol references across Tier 1 & Tier 2 languages.
- **Allfather: Diff Impact Analysis** — blast radius, reverse callers/importers, likely forgotten co-changes, and recommended tests.
- **Allfather: Run Diagnostics (Doctor)** — verifies offline model assets, optional extras (`watchfiles`, `epzero`, `languages`, `onnxruntime`), local daemon, and MCP configs.

## Local Development / Sideload

1. Open `extensions/vscode` in VS Code or Cursor and press `F5`, or package with `npx @vscode/vsce package`.
2. By default the extension invokes `uvx allfather ...` (or set `allfather.command` to your local `.venv/Scripts/allfather` / `allfather` binary and `allfather.argsPrefix` to `[]`).
3. Prefer CLI auto-configuration? Run `uvx allfather init --target vscode --rules` (or `--target cursor`).
