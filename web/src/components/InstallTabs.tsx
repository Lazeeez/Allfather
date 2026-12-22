import { useState } from "preact/hooks";

interface Snippet {
  id: string;
  label: string;
  badge: string;
  summary: string;
  commands: { comment: string; cmd: string }[];
  note: string;
}

const TABS: Snippet[] = [
  {
    id: "cli",
    label: "Local CLI",
    badge: "PyPI 0.2.0",
    summary: "Run 100% offline on private repositories in 50+ programming languages with zero API keys.",
    commands: [
      { comment: "Zero-install bug localization with uvx", cmd: 'uvx allfather locate "redirect drops Authorization header" --path .' },
      { comment: "Structured search with filters & trigram /regex/", cmd: 'uvx allfather query "lang:py calls:rebuild_auth -path:tests" --path .' },
      { comment: "Or install globally with optional speed & AST extras", cmd: 'pip install "allfather[watch,epzero,languages]"' },
    ],
    note: "Includes bundled LambdaMART rankers, calibrated confidence, and 16 MB static code embeddings out of the box.",
  },
  {
    id: "mcp",
    label: "AI Agents (MCP)",
    badge: "10 tools",
    summary: "Wire Allfather's 10-tool stdio MCP server into Claude Code, Cursor, VS Code, Codex, and Windsurf in one command.",
    commands: [
      { comment: "Auto-detect installed clients & write MCP config + agent rules", cmd: "uvx allfather init --rules" },
      { comment: "Verify bundled models, extras, and MCP setup", cmd: "uvx allfather doctor --path ." },
    ],
    note: "Exposes locate_bug, get_context_pack, search_code, inspect_symbol, find_references, call_neighbors, co_change_neighbors, diff_impact, run_probe, and repo_status.",
  },
  {
    id: "daemon",
    label: "Private Daemon",
    badge: "< 25 ms",
    summary: "Keep large private monorepos hot in memory and search them visually from allfather.dev with zero cloud upload.",
    commands: [
      { comment: "Start a multi-repo daemon with native OS file watching", cmd: "allfather serve --repo api=../api --repo web=../web --watch" },
      { comment: "Check blast radius & forgotten co-changes before opening a PR", cmd: "allfather impact --ref main..HEAD --path ." },
    ],
    note: "Repeat CLI commands forward automatically to the warm daemon; click Local daemon on /search to bridge your browser directly to 127.0.0.1.",
  },
  {
    id: "github",
    label: "GitHub URL & Action",
    badge: "Zero LLM cost",
    summary: "Jump straight from any GitHub issue or PR, or auto-comment culprit functions and PR blast radius on every repository event.",
    commands: [
      { comment: "URL shortcut: swap github.com for allfather.dev on any repo, issue, or PR", cmd: "https://allfather.dev/pallets/flask/issues/5472" },
      { comment: "Add to .github/workflows/allfather.yml", cmd: "- uses: Lazeeez/Allfather@main" },
    ],
    note: "Comments top culprit functions on opened issues and impacted callers, forgotten co-changes, and recommended tests on pull requests — or install our Chrome/Firefox extension (extensions/browser/) for a 1-click button on every GitHub issue & PR.",
  },
];

async function copy(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

export function InstallTabs() {
  const [active, setActive] = useState(TABS[0].id);
  const [copiedCmd, setCopiedCmd] = useState<string | null>(null);
  const current = TABS.find((t) => t.id === active) ?? TABS[0];

  const onCopy = async (cmd: string) => {
    if (await copy(cmd)) {
      setCopiedCmd(cmd);
      window.setTimeout(() => setCopiedCmd((prev) => (prev === cmd ? null : prev)), 1600);
    }
  };

  return (
    <div class="install-card card frame">
      <div class="install-tablist" role="tablist" aria-label="Ways to run Allfather">
        {TABS.map((t) => {
          const on = t.id === current.id;
          return (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={on}
              aria-controls={`install-panel-${t.id}`}
              id={`install-tab-${t.id}`}
              class={`install-tab${on ? " on" : ""}`}
              onClick={() => setActive(t.id)}
            >
              <span>{t.label}</span>
              <span class="install-badge">{t.badge}</span>
            </button>
          );
        })}
      </div>

      <div
        key={current.id}
        id={`install-panel-${current.id}`}
        role="tabpanel"
        aria-labelledby={`install-tab-${current.id}`}
        class="install-panel"
      >
        <p class="install-summary">{current.summary}</p>
        <div class="install-commands">
          {current.commands.map(({ comment, cmd }) => (
            <div class="install-cmd" key={cmd}>
              <div class="install-cmd-text">
                <span class="install-comment"># {comment}</span>
                <code>{cmd}</code>
              </div>
              <button
                type="button"
                class={`btn small${copiedCmd === cmd ? " primary" : ""}`}
                onClick={() => void onCopy(cmd)}
                aria-label={`Copy command: ${cmd}`}
              >
                {copiedCmd === cmd ? "Copied ✓" : "Copy"}
              </button>
            </div>
          ))}
        </div>
        <div class="install-foot">
          <p class="note">{current.note}</p>
          <div class="install-links">
            <a href="https://github.com/Lazeeez/Allfather/blob/main/docs/getting-started.md" target="_blank" rel="noopener">
              5-min Getting Started ↗
            </a>
            <a href="https://github.com/Lazeeez/Allfather/blob/main/docs/local-cli-and-mcp.md" target="_blank" rel="noopener">
              CLI &amp; MCP Docs ↗
            </a>
            <a href="https://pypi.org/project/allfather/" target="_blank" rel="noopener">
              PyPI ↗
            </a>
          </div>
        </div>
      </div>
    </div>
  );
}
