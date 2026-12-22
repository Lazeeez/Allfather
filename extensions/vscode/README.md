# Allfather VS Code & Cursor Extension

Zero-dependency extension that registers Allfather's **10-tool** local MCP server (`allfather mcp --path <workspace> --watch`) automatically and adds five instant Command Palette commands powered by your local Allfather CLI.

Your code stays 100% on your machine — no API keys or cloud indexing required.

---

## Quick Setup (1 Minute)

### Option A — Auto-configure via CLI (fastest for MCP)
Inside your project folder, run:

```bash
uvx allfather init --target vscode --rules   # for VS Code
uvx allfather init --target cursor --rules   # for Cursor
```

### Option B — Run or package the full VS Code extension
1. Make sure `uvx` (from [uv](https://docs.astral.sh/uv/)) or `pip install allfather` is available on your `$PATH`.
2. Open `extensions/vscode` in VS Code or Cursor and press **`F5`** to launch an Extension Development Host — or build a `.vsix` installer:
   ```bash
   cd extensions/vscode
   npx @vscode/vsce package
   code --install-extension allfather-code-search-0.2.0.vsix
   ```

---

## Commands (`Ctrl+Shift+P` / `Cmd+Shift+P`)

| Command | What it does | Example input |
|---|---|---|
| **Allfather: Locate Bug** | Ranks culprit functions & files with calibrated confidence, call graph, and Git co-change intelligence | `redirect drops Authorization header` |
| **Allfather: Search Code (Filters & Regex)** | Structured search with `lang:`, `path:`, `-path:`, `sym:`, `calls:`, `calledby:`, `imports:`, and trigram `/regex/` | `lang:ts calls:verifyJwt -path:legacy` |
| **Allfather: Find References at Cursor** | Finds every real definition and call site for the symbol under your cursor (ignores comments and strings) | *(uses word under cursor)* |
| **Allfather: Diff Impact Analysis** | Shows reverse callers, likely forgotten co-change files, and recommended tests for your uncommitted edits or a Git ref | *(press Enter for working tree, or `HEAD~1`)* |
| **Allfather: Run Diagnostics (Doctor)** | Verifies offline assets, optional extras (`watch`, `epzero`, `languages`, `onnx`), active daemon, and MCP setup | *(no input needed)* |

---

## Settings

| Setting | Default | Description |
|---|---|---|
| `allfather.command` | `"uvx"` | Executable used to launch Allfather (`"uvx"`, `"allfather"`, or a full path like `.venv/bin/allfather`) |
| `allfather.argsPrefix` | `["allfather"]` | Arguments placed before the subcommand (keep `["allfather"]` for `uvx`; set to `[]` if calling `allfather` directly) |
| `allfather.watch` | `true` | Keep the MCP index automatically synchronized as you edit files |
| `allfather.rerank` | `false` | Enable optional local GPU cross-encoder reranking when a LoRA adapter is available |

---

## Troubleshooting

- **`uvx: command not found`:** Install `pip install allfather`, then set `allfather.command` to `"allfather"` and `allfather.argsPrefix` to `[]` in VS Code Settings.
- **Want < 25 ms responses on a huge monorepo?** Run `allfather serve --repo . --watch` in your terminal — the extension's CLI commands automatically reuse the warm daemon.

## See Also
- [5-Minute Getting Started Guide](../../docs/getting-started.md)
- [Full CLI, Daemon & MCP Reference](../../docs/local-cli-and-mcp.md)
