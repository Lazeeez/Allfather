# Allfather Browser Extension (Chrome, Edge, Brave, Arc & Firefox)

Zero-dependency Manifest V3 extension that adds a one-click **"Find culprit (Allfather) ↗"** button directly onto GitHub Issues, Pull Requests, and repositories.

- **Zero tracking, zero data collection:** Uses only `activeTab` and a lightweight content script on `github.com`.
- **Works with GitHub's SPA navigation:** Updates automatically as you click between issues, PRs, and code tabs.
- **Quick popup:** Click the toolbar icon on any GitHub page to jump straight into `allfather.dev` or copy `uvx allfather init --rules`.

---

## Install in 30 Seconds (Load Unpacked)

### Chrome / Edge / Brave / Arc
1. Open `chrome://extensions` (or `edge://extensions`, `brave://extensions`).
2. Turn on **Developer mode** (top-right toggle).
3. Click **Load unpacked** and select this folder (`extensions/browser`).
4. Visit any GitHub Issue or PR — you'll see **Find culprit (Allfather) ↗** right in the header!

### Firefox
1. Open `about:debugging#/runtime/this-firefox`.
2. Click **Load Temporary Add-on…** and choose `extensions/browser/manifest.json`.

---

## See Also
- [5-Minute Getting Started Guide](../../docs/getting-started.md)
- [VS Code & Cursor Extension](../vscode/README.md)
- [Neovim Plugin](../../contrib/nvim/README.md)
