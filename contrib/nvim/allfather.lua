-- Drop-in Neovim integration for Allfather (`--format vimgrep`).
-- Supports Telescope, fzf-lua, or native Neovim quickfix out of the box.
--
-- Usage (lazy.nvim or init.lua):
--   dofile("/path/to/Allfather/contrib/nvim/allfather.lua").setup({
--     cmd = "allfather", -- or "uvx allfather"
--   })

local M = {}

local config = {
  cmd = "allfather",
  extra_locate_args = {},
}

local function build_cmd(subcmd, query, extra)
  local parts = vim.split(config.cmd, "%s+", { trimempty = true })
  table.insert(parts, subcmd)
  table.insert(parts, "--format")
  table.insert(parts, "vimgrep")
  if extra then
    for _, arg in ipairs(extra) do
      table.insert(parts, arg)
    end
  end
  if query and query ~= "" then
    table.insert(parts, query)
  end
  return parts
end

local function parse_vimgrep(lines)
  local items = {}
  for _, line in ipairs(lines) do
    local filename, lnum, col, text = line:match("^([^:]+):(%d+):(%d+):(.*)$")
    if filename then
      table.insert(items, {
        filename = filename,
        lnum = tonumber(lnum) or 1,
        col = tonumber(col) or 1,
        text = text,
      })
    end
  end
  return items
end

local function show_results(title, items)
  if #items == 0 then
    vim.notify("Allfather: no results", vim.log.levels.INFO)
    return
  end

  local ok_tel, pickers = pcall(require, "telescope.pickers")
  if ok_tel then
    local finders = require("telescope.finders")
    local conf = require("telescope.config").values
    pickers
      .new({}, {
        prompt_title = title,
        finder = finders.new_table({
          results = items,
          entry_maker = function(entry)
            return {
              value = entry,
              display = string.format("%s:%d  %s", entry.filename, entry.lnum, entry.text),
              ordinal = entry.filename .. " " .. entry.text,
              filename = entry.filename,
              lnum = entry.lnum,
              col = entry.col,
            }
          end,
        }),
        previewer = conf.grep_previewer({}),
        sorter = conf.generic_sorter({}),
      })
      :find()
    return
  end

  vim.fn.setqflist({}, " ", { title = title, items = items })
  vim.cmd("copen")
end

local function run_allfather(title, subcmd, query, extra)
  local cmd = build_cmd(subcmd, query, extra)
  vim.system(cmd, { text = true, cwd = vim.fn.getcwd() }, function(obj)
    vim.schedule(function()
      if obj.code ~= 0 then
        vim.notify("Allfather failed: " .. (obj.stderr or ""), vim.log.levels.ERROR)
        return
      end
      local lines = vim.split(obj.stdout or "", "\n", { trimempty = true })
      show_results(title, parse_vimgrep(lines))
    end)
  end)
end

function M.locate(query)
  if not query or query == "" then
    vim.ui.input({ prompt = "Allfather locate bug: " }, function(input)
      if input and input ~= "" then
        run_allfather("Allfather Locate", "locate", input, config.extra_locate_args)
      end
    end)
    return
  end
  run_allfather("Allfather Locate", "locate", query, config.extra_locate_args)
end

function M.query(expr)
  if not expr or expr == "" then
    vim.ui.input({ prompt = "Allfather query (lang:/path:/sym://regex/): " }, function(input)
      if input and input ~= "" then
        run_allfather("Allfather Query", "query", input)
      end
    end)
    return
  end
  run_allfather("Allfather Query", "query", expr)
end

function M.refs(symbol)
  local target = (symbol and symbol ~= "") and symbol or vim.fn.expand("<cword>")
  if target == "" then
    vim.notify("Allfather refs: no symbol under cursor", vim.log.levels.WARN)
    return
  end
  run_allfather("Allfather Refs: " .. target, "refs", target)
end

function M.setup(opts)
  config = vim.tbl_deep_extend("force", config, opts or {})
  vim.api.nvim_create_user_command("AllfatherLocate", function(o)
    M.locate(o.args)
  end, { nargs = "*" })
  vim.api.nvim_create_user_command("AllfatherQuery", function(o)
    M.query(o.args)
  end, { nargs = "*" })
  vim.api.nvim_create_user_command("AllfatherRefs", function(o)
    M.refs(o.args)
  end, { nargs = "?" })
end

return M
