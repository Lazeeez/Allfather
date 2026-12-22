const api = typeof browser !== "undefined" ? browser : chrome;

async function init() {
  const status = document.getElementById("status");
  const openBtn = document.getElementById("open-btn");
  const copyBtn = document.getElementById("copy-mcp");

  copyBtn?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText("uvx allfather init --rules");
      copyBtn.textContent = "Copied ✓";
      setTimeout(() => { copyBtn.textContent = "Copy 1-line MCP setup"; }, 1600);
    } catch {
      copyBtn.textContent = "Copy failed";
    }
  });

  try {
    const tabs = await api.tabs.query({ active: true, currentWindow: true });
    const rawUrl = tabs?.[0]?.url || "";
    const u = new URL(rawUrl);
    if (u.hostname === "github.com") {
      const parts = u.pathname.split("/").filter(Boolean);
      if (parts.length >= 2) {
        const [owner, repo, kind, num] = parts;
        const isItem = (kind === "issues" || kind === "pull") && num && /^\d+$/.test(num);
        const dest = isItem
          ? `https://allfather.dev/${owner}/${repo}/${kind}/${num}`
          : `https://allfather.dev/${owner}/${repo}`;
        if (openBtn) {
          openBtn.href = dest;
          openBtn.textContent = isItem ? `Open ${owner}/${repo}#${num} in Allfather ↗` : `Search ${owner}/${repo} in Allfather ↗`;
        }
        if (status) {
          status.textContent = isItem
            ? `Detected GitHub ${kind === "pull" ? "PR" : "issue"} ${owner}/${repo}#${num}.`
            : `Detected GitHub repository ${owner}/${repo}.`;
        }
      }
    }
  } catch {
    // Non-GitHub or restricted tab: keep default button
  }
}

void init();
