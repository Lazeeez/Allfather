// Zero-dependency VS Code / Cursor extension wrapping Allfather's CLI, pre-turn hook, & 10-tool MCP server.
const vscode = require("vscode");
const { execFile } = require("node:child_process");
const path = require("node:path");

function getConfig() {
  const cfg = vscode.workspace.getConfiguration("allfather");
  return {
    command: cfg.get("command", "uvx"),
    argsPrefix: cfg.get("argsPrefix", ["allfather"]),
    watch: cfg.get("watch", true),
    rerank: cfg.get("rerank", false),
  };
}

function workspaceRoot() {
  const folder = vscode.workspace.workspaceFolders?.[0];
  if (!folder) {
    vscode.window.showWarningMessage("Allfather: open a workspace folder first.");
    return null;
  }
  return folder.uri.fsPath;
}

function runExec(command, args, cwd) {
  return new Promise((resolve, reject) => {
    execFile(command, args, { cwd, maxBuffer: 16 * 1024 * 1024 }, (err, stdout, stderr) => {
      if (err) {
        reject(new Error(stderr?.trim() || err.message));
        return;
      }
      resolve(stdout);
    });
  });
}

async function runAllfatherJson(subArgs, cwd, positional = []) {
  const { command, argsPrefix } = getConfig();
  const tail = positional.length ? ["--", ...positional] : [];
  const args = [...argsPrefix, ...subArgs, "--json", ...tail];
  const stdout = await runExec(command, args, cwd);
  try {
    return JSON.parse(stdout);
  } catch (parseErr) {
    throw new Error(`Invalid JSON from Allfather: ${parseErr.message}`);
  }
}

function parseGitHubRepo(remoteUrl) {
  if (!remoteUrl) return null;
  const trimmed = remoteUrl.trim().replace(/\.git$/, "");
  const ssh = trimmed.match(/github\.com[:/]([\w.-]+\/[\w.-]+)$/i);
  return ssh ? ssh[1] : null;
}

function buildShareLink(repoSlug, query) {
  const base = `https://allfather.dev/search?repo=${encodeURIComponent(repoSlug)}`;
  const clean = (query || "").trim().slice(0, 400);
  return clean ? `${base}#q=${encodeURIComponent(clean)}` : base;
}

async function openLocation(root, relPath, line = 1) {
  const uri = vscode.Uri.file(path.join(root, relPath));
  const doc = await vscode.workspace.openTextDocument(uri);
  const editor = await vscode.window.showTextDocument(doc);
  const pos = new vscode.Position(Math.max(0, line - 1), 0);
  editor.selection = new vscode.Selection(pos, pos);
  editor.revealRange(new vscode.Range(pos, pos), vscode.TextEditorRevealType.InCenter);
}

async function showHitPicker(root, title, items) {
  if (!items.length) {
    vscode.window.showInformationMessage(`${title}: no matches found.`);
    return;
  }
  const picked = await vscode.window.showQuickPick(items, { title, matchOnDescription: true, matchOnDetail: true });
  if (picked) await openLocation(root, picked.relPath, picked.line);
}

function activate(context) {
  const output = vscode.window.createOutputChannel("Allfather");

  // Status bar item surfacing live index & Epzero multi-view backend state.
  const statusBar = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 95);
  statusBar.command = "allfather.doctor";
  statusBar.text = "$(search) Allfather";
  statusBar.tooltip = "Allfather Local Code Search — click to run diagnostics";
  statusBar.show();

  const refreshStatus = async () => {
    const root = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
    if (!root) return;
    try {
      const info = await runAllfatherJson(["status", "--path", root], root);
      const backend = info.multi_view_backend === "epzero" ? "Epzero" : "NumPy";
      const units = typeof info.units === "number" ? info.units.toLocaleString("en-US") : "?";
      statusBar.text = `$(search) Allfather · ${backend}`;
      statusBar.tooltip = `Allfather (${units} units · multi-view: ${backend}) — click to run diagnostics`;
    } catch {
      statusBar.text = "$(search) Allfather";
      statusBar.tooltip = "Allfather Local Code Search — click to run diagnostics";
    }
  };
  void refreshStatus();

  // Register MCP Server Definition Provider when supported by the host editor (VS Code 1.99+ / Cursor).
  if (vscode.lm && typeof vscode.lm.registerMcpServerDefinitionProvider === "function") {
    const emitter = new vscode.EventEmitter();
    context.subscriptions.push(
      emitter,
      vscode.lm.registerMcpServerDefinitionProvider("allfather.mcp", {
        onDidChangeMcpServerDefinitions: emitter.event,
        provideMcpServerDefinitions() {
          const root = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
          if (!root) return [];
          const { command, argsPrefix, watch, rerank } = getConfig();
          const args = [...argsPrefix, "mcp", "--path", root];
          if (watch) args.push("--watch");
          if (rerank) args.push("--rerank");
          return [new vscode.McpStdioServerDefinition("Allfather Local Code Search", command, args, {}, "0.3.0")];
        },
      }),
      vscode.workspace.onDidChangeConfiguration((e) => {
        if (e.affectsConfiguration("allfather")) emitter.fire();
      }),
    );
  }

  context.subscriptions.push(
    output,
    statusBar,
    vscode.commands.registerCommand("allfather.locateBug", async () => {
      const root = workspaceRoot();
      if (!root) return;
      const query = await vscode.window.showInputBox({
        prompt: "Describe the bug or paste an error / stack trace",
        placeHolder: "e.g. redirect drops Authorization header on cross-host retry",
      });
      if (!query?.trim()) return;
      try {
        const { rerank } = getConfig();
        const extra = rerank ? ["--rerank"] : [];
        const res = await vscode.window.withProgress(
          { location: vscode.ProgressLocation.Notification, title: "Allfather: locating bug…" },
          () => runAllfatherJson(["locate", "--path", root, ...extra], root, [query]),
        );
        const items = (res.hits || []).map((h, i) => ({
          label: `#${i + 1} ${h.qualname}`,
          description: `${h.path}:${h.start_line}`,
          detail: (h.reasons || []).join(" · ") || res.diagnostics?.guidance || "",
          relPath: h.path,
          line: h.start_line,
        }));
        await showHitPicker(root, `Allfather Locate (${res.diagnostics?.confidence_band || "ranked"})`, items);
      } catch (err) {
        output.appendLine(String(err));
        vscode.window.showErrorMessage(`Allfather locate failed: ${err.message}`);
      }
    }),

    vscode.commands.registerCommand("allfather.searchCode", async () => {
      const root = workspaceRoot();
      if (!root) return;
      const query = await vscode.window.showInputBox({
        prompt: "Structured code search (lang:, path:, sym:, calls:, calledby:, imports:, /regex/)",
        placeHolder: "e.g. lang:py path:src/ calls:validate /timeout|retry/",
      });
      if (!query?.trim()) return;
      try {
        const res = await runAllfatherJson(["query", "--path", root], root, [query]);
        const items = (res.hits || []).map((h) => ({
          label: h.qualname,
          description: `${h.path}:${h.start_line}`,
          detail: h.matches?.[0]?.text || h.preview || "",
          relPath: h.path,
          line: h.start_line,
        }));
        await showHitPicker(root, "Allfather Search Code", items);
      } catch (err) {
        output.appendLine(String(err));
        vscode.window.showErrorMessage(`Allfather query failed: ${err.message}`);
      }
    }),

    vscode.commands.registerCommand("allfather.findReferences", async () => {
      const root = workspaceRoot();
      const editor = vscode.window.activeTextEditor;
      if (!root || !editor) return;
      const range = editor.document.getWordRangeAtPosition(editor.selection.active);
      const sym = range ? editor.document.getText(range) : await vscode.window.showInputBox({ prompt: "Symbol name" });
      if (!sym?.trim()) return;
      try {
        const res = await runAllfatherJson(["refs", "--path", root], root, [sym]);
        const items = (res.references || []).map((r) => ({
          label: `${r.path}:${r.line}`,
          description: r.kind,
          detail: r.snippet,
          relPath: r.path,
          line: r.line,
        }));
        await showHitPicker(root, `References to ${sym} (${res.total || 0})`, items);
      } catch (err) {
        output.appendLine(String(err));
        vscode.window.showErrorMessage(`Allfather refs failed: ${err.message}`);
      }
    }),

    vscode.commands.registerCommand("allfather.diffImpact", async () => {
      const root = workspaceRoot();
      if (!root) return;
      try {
        const res = await runAllfatherJson(["impact", "--path", root], root);
        output.clear();
        output.appendLine(`=== Allfather Diff Impact (${res.ref}) ===`);
        output.appendLine(`Changed files: ${(res.changed_files || []).length}`);
        output.appendLine(`Impacted callers: ${(res.impacted_callers || []).length}`);
        output.appendLine(`Likely forgotten co-changes: ${(res.likely_forgotten_co_changes || []).length}`);
        output.appendLine(`Recommended tests: ${(res.recommended_tests || []).length}`);
        output.appendLine("");
        output.appendLine(JSON.stringify(res, null, 2));
        output.show(true);
      } catch (err) {
        output.appendLine(String(err));
        vscode.window.showErrorMessage(`Allfather impact failed: ${err.message}`);
      }
    }),

    vscode.commands.registerCommand("allfather.installHook", async () => {
      const root = workspaceRoot();
      if (!root) return;
      try {
        const { command, argsPrefix } = getConfig();
        const out = await runExec(command, [...argsPrefix, "init", "--hook", "--path", root], root);
        output.appendLine(out.trim());
        vscode.window.showInformationMessage("Allfather: Claude Code pre-turn hook installed in .claude/settings.local.json.");
        void refreshStatus();
      } catch (err) {
        output.appendLine(String(err));
        vscode.window.showErrorMessage(`Allfather hook install failed: ${err.message}`);
      }
    }),

    vscode.commands.registerCommand("allfather.copyShareLink", async () => {
      const root = workspaceRoot();
      if (!root) return;
      try {
        const remote = await runExec("git", ["remote", "get-url", "origin"], root);
        const repoSlug = parseGitHubRepo(remote);
        if (!repoSlug) {
          vscode.window.showWarningMessage("Allfather: could not detect a GitHub origin remote.");
          return;
        }
        const editor = vscode.window.activeTextEditor;
        const selected = editor && !editor.selection.isEmpty ? editor.document.getText(editor.selection) : "";
        let excerpt = "";
        if (selected.trim()) {
          const preview = selected.slice(0, 400);
          const choice = await vscode.window.showInformationMessage(
            "Copy repository link or include the selected code?",
            { modal: true, detail: "Recipients can read any included text in the URL.\n\n" + preview },
            "Repository only", "Include selection"
          );
          if (!choice) return;
          if (choice === "Include selection") excerpt = preview;
        }
        const url = buildShareLink(repoSlug, excerpt);
        await vscode.env.clipboard.writeText(url);
        vscode.window.showInformationMessage("Allfather link copied.");
      } catch (err) {
        output.appendLine(String(err));
        vscode.window.showErrorMessage(`Allfather copy link failed: ${err.message}`);
      }
    }),

    vscode.commands.registerCommand("allfather.doctor", async () => {
      const root = workspaceRoot();
      if (!root) return;
      try {
        const res = await runAllfatherJson(["doctor", "--path", root], root);
        output.clear();
        output.appendLine(`=== Allfather Doctor (v${res.version}) ===`);
        output.appendLine(JSON.stringify(res, null, 2));
        output.show(true);
        const status = res.ok ? "Allfather environment OK" : "Allfather found setup hints (see Output)";
        vscode.window.showInformationMessage(status);
        void refreshStatus();
      } catch (err) {
        output.appendLine(String(err));
        vscode.window.showErrorMessage(`Allfather doctor failed: ${err.message}`);
      }
    }),
  );
}

function deactivate() {}

module.exports = { activate, deactivate, parseGitHubRepo, buildShareLink };
