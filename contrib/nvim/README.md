# Allfather Neovim Plugin

Zero-dependency Neovim integration powered by `allfather --format vimgrep`.

- Automatically opens results in **Telescope** (with live file preview) if installed, or falls back cleanly to Neovim's built-in **Quickfix** list (`:copen`).
- Runs asynchronously (`vim.system`) so your editor never freezes.
- Automatically connects to a running `allfather serve --watch` daemon for **< 25 ms** repeat lookups.

---

## Requirements

- Neovim `>= 0.10`
- `allfather` on your `$PATH` (`pip install allfather`), **or** `uvx` (`cmd = "uvx allfather"`)

---

## Installation

### Option 1 — `lazy.nvim` (recommended)
Add this to your `lazy.nvim` plugin spec:

```lua
{
  dir = "/path/to/Allfather/contrib/nvim", -- or copy allfather.lua into your config
  name = "allfather",
  config = function()
    local allfather = dofile("/path/to/Allfather/contrib/nvim/allfather.lua")
    allfather.setup({
      cmd = "allfather", -- or "uvx allfather" if you didn't pip install globally
      extra_locate_args = { "--boost-history" }, -- optional extra flags for :AllfatherLocate
    })

    -- Helpful keymaps
    vim.keymap.set("n", "<leader>al", "<cmd>AllfatherLocate<cr>", { desc = "Allfather: Locate bug" })
    vim.keymap.set("n", "<leader>aq", "<cmd>AllfatherQuery<cr>", { desc = "Allfather: Structured query" })
    vim.keymap.set("n", "<leader>ar", "<cmd>AllfatherRefs<cr>", { desc = "Allfather: References under cursor" })
  end,
}
```

### Option 2 — Plain `init.lua`
Copy `allfather.lua` into `~/.config/nvim/lua/allfather.lua` and add:

```lua
require("allfather").setup({
  cmd = "allfather", -- or "uvx allfather"
})
```

---

## Commands & Examples

| Command | What it does | Example |
|---|---|---|
| `:AllfatherLocate [query]` | Ranks the most likely culprit functions for a bug report (prompts interactively if empty) | `:AllfatherLocate timeout when retrying 502` |
| `:AllfatherQuery [expr]` | Runs structured search with filters & `/regex/` (prompts interactively if empty) | `:AllfatherQuery lang:py calls:parse_url` |
| `:AllfatherRefs [symbol]` | Finds comment/string-immune AST references (defaults to `<cword>` under cursor) | `:AllfatherRefs` or `:AllfatherRefs validate_token` |

### Pro Tip: Instant Sub-25ms Results
Start the background daemon once per project in a terminal:

```bash
allfather serve --repo . --watch
```

Every `:AllfatherLocate`, `:AllfatherQuery`, and `:AllfatherRefs` call inside Neovim will automatically hit the warm daemon.

---

## See Also
- [5-Minute Getting Started Guide](../../docs/getting-started.md)
- [Full CLI, Daemon & MCP Reference](../../docs/local-cli-and-mcp.md)
