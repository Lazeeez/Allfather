import assert from "node:assert/strict";
import Module from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const registeredCommands = new Map();
let statusBarItem;
let clipboardText = "";
const infoMessages = [];

const mockVscode = {
  StatusBarAlignment: { Left: 1, Right: 2 },
  ProgressLocation: { Notification: 15 },
  TextEditorRevealType: { InCenter: 2 },
  workspace: {
    workspaceFolders: [{ uri: { fsPath: path.resolve(__dirname, "..", "..") } }],
    getConfiguration: () => ({
      get: (key, fallback) => ({ command: "echo", argsPrefix: [], watch: true, rerank: false }[key] ?? fallback),
    }),
    onDidChangeConfiguration: () => ({ dispose() {} }),
  },
  window: {
    activeTextEditor: {
      selection: { isEmpty: false },
      document: { getText: () => "redirect drops Authorization header" },
    },
    createOutputChannel: () => ({ appendLine() {}, clear() {}, show() {}, dispose() {} }),
    createStatusBarItem: () => {
      statusBarItem = { text: "", tooltip: "", command: "", shown: false, show() { this.shown = true; }, dispose() {} };
      return statusBarItem;
    },
    showInformationMessage: (msg) => { infoMessages.push(msg); return Promise.resolve(); },
    showWarningMessage: (msg) => { infoMessages.push(msg); return Promise.resolve(); },
    showErrorMessage: (msg) => { throw new Error(`Unexpected error toast: ${msg}`); },
    showInputBox: () => Promise.resolve(""),
  },
  commands: {
    registerCommand: (id, fn) => {
      registeredCommands.set(id, fn);
      return { dispose() {} };
    },
  },
  env: {
    clipboard: {
      writeText: async (txt) => { clipboardText = txt; },
    },
  },
};

const origLoad = Module._load;
Module._load = function (request, parent, isMain) {
  if (request === "vscode") return mockVscode;
  return origLoad.call(this, request, parent, isMain);
};

const ext = origLoad.call(Module, path.join(__dirname, "extension.js"), null, false);

// 1. Helper unit checks
assert.equal(ext.parseGitHubRepo("https://github.com/Lazeeez/Allfather.git"), "Lazeeez/Allfather");
assert.equal(ext.parseGitHubRepo("git@github.com:Lazeeez/Allfather.git"), "Lazeeez/Allfather");
assert.equal(ext.parseGitHubRepo("https://gitlab.com/foo/bar"), null);
assert.equal(
  ext.buildShareLink("Lazeeez/Allfather", "bug in hook"),
  "https://allfather.dev/search?repo=Lazeeez%2FAllfather#q=bug%20in%20hook",
);

// 2. Activation + command registration + status bar + copyShareLink E2E
const context = { subscriptions: [] };
ext.activate(context);
assert.equal(statusBarItem.shown, true);
assert.equal(statusBarItem.command, "allfather.doctor");
for (const cmd of [
  "allfather.locateBug",
  "allfather.searchCode",
  "allfather.findReferences",
  "allfather.diffImpact",
  "allfather.installHook",
  "allfather.copyShareLink",
  "allfather.doctor",
]) {
  assert(registeredCommands.has(cmd), `Missing command ${cmd}`);
}

await registeredCommands.get("allfather.copyShareLink")();
assert(
  clipboardText.startsWith("https://allfather.dev/search?repo=Lazeeez%2FAllfather#q=redirect"),
  `Unexpected copied share link: ${clipboardText}`,
);
assert(infoMessages.some((m) => m.includes("Copied shareable link:")));

console.log("VS Code extension E2E passed:", registeredCommands.size, "commands verified");
