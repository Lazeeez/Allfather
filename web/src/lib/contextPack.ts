import { band, measurable } from "../engine/confidence.ts";
import { githubUrl } from "../engine/github.ts";
import type { RepoInfo, WireFile, WireHit } from "../worker/protocol.ts";

export type ExportFormat = "pack" | "prompt" | "github";

export interface ContextPackInput {
  info: Pick<RepoInfo, "repo" | "branch" | "scope" | "via" | "files" | "units"> & { sha?: string | null };
  query: string;
  stage: string;
  hits: readonly WireHit[];
  files?: readonly WireFile[];
  confidence?: number;
  maxFunctions?: number;
  maxChars?: number;
}

function confidenceLine(query: string, p?: number): string {
  if (p == null) return "Not estimated";
  if (!measurable(query)) return "Too short to estimate (<50 chars)";
  const b = band(p);
  const pct = Math.round(p * 100);
  const guidance =
    b === "high"
      ? "Inspect the top 1-3 functions directly before broad search."
      : b === "medium"
        ? "Verify top candidates and check callers/callees before editing."
        : "Low confidence: do not anchor on #1; widen search across the repository.";
  return `${b.toUpperCase()} (~${pct}% chance a fix function is in top 10) — ${guidance}`;
}

export function buildContextPack(input: ContextPackInput): string {
  const { info, query, stage, hits, files, confidence } = input;
  const maxFunctions = input.maxFunctions ?? 5;
  const maxChars = input.maxChars ?? 12_000;
  const scopePart = info.scope ? ` / ${info.scope}` : "";
  const lines = [
    "# Allfather Localization Context Pack",
    "",
    `- **Repository:** \`${info.repo}${scopePart}\` (${info.branch}, via ${info.via})`,
    `- **Indexed:** ${info.files.toLocaleString()} files, ${info.units.toLocaleString()} functions/classes (stage: \`${stage}\`)`,
    `- **Confidence:** ${confidenceLine(query, confidence)}`,
    "",
    "## Bug Report",
    "",
    query.trim().slice(0, 1500),
    "",
    "## Top Candidate Functions",
    "",
  ];
  let used = lines.reduce((n, l) => n + l.length + 1, 0);
  for (let i = 0; i < Math.min(maxFunctions, hits.length); i++) {
    const h = hits[i];
    const endLine = h.line + Math.max(0, h.text.split("\n").length - 1);
    const reasons = h.reasons.length ? h.reasons.join(", ") : "lexical/semantic match";
    const why = h.why?.length
      ? ` | **Why:** ${h.why.slice(0, 3).map(([lbl, v]) => `${lbl} (${v >= 0 ? "+" : ""}${v.toFixed(2)})`).join(", ")}`
      : "";
    let block = `### ${i + 1}. \`${h.qualname}\` — \`${h.path}:${h.line}-${endLine}\`\n- **Signals:** ${reasons}${why}\n`;
    if (h.callers?.length) block += `- **Callers:** ${h.callers.slice(0, 4).map((c) => `\`${c}\``).join(", ")}\n`;
    if (h.callees?.length) block += `- **Callees:** ${h.callees.slice(0, 4).map((c) => `\`${c}\``).join(", ")}\n`;
    const budget = maxChars - used - block.length - 32;
    if (budget > 120 && h.text) {
      const ext = h.path.split(".").pop() ?? "";
      const snippet = h.text.length > budget ? `${h.text.slice(0, budget)}\n// ... truncated ...` : h.text;
      block += `\n\`\`\`${ext}\n${snippet}\n\`\`\`\n`;
    }
    if (used + block.length > maxChars && i > 0) break;
    lines.push(block.trimEnd(), "");
    used += block.length + 1;
  }
  if (files?.length) {
    lines.push("## Top Candidate Files", "");
    for (let i = 0; i < Math.min(5, files.length); i++) {
      const f = files[i];
      const fns = f.functions.slice(0, 3).map((u) => `\`${u.qualname}\``).join(", ");
      lines.push(`${i + 1}. \`${f.path}\`${fns ? ` — ${fns}` : ""}`);
    }
  }
  return `${lines.join("\n").trim()}\n`;
}

/** Ready-to-paste bug-fix prompt for Claude, ChatGPT, or Cursor with minimal-token code context. */
export function buildAiFixPrompt(input: ContextPackInput): string {
  const pack = buildContextPack({ ...input, maxFunctions: input.maxFunctions ?? 4, maxChars: input.maxChars ?? 10_000 });
  return [
    "You are a senior software engineer diagnosing a bug. Use the Allfather localization context below as a starting point.",
    "",
    "Please:",
    "1. Identify the root cause in the candidate functions below (or say if another caller/callee must be inspected first).",
    "2. Propose the smallest, cleanest patch with exact file paths and line numbers.",
    "3. List the targeted unit tests to add or run to verify the fix without regressions.",
    "",
    "---",
    "",
    pack.trim(),
    "",
  ].join("\n");
}

/** Concise Markdown comment with clickable GitHub links ready to paste into an issue or PR. */
export function buildGithubComment(input: ContextPackInput): string {
  const { info, query, stage, hits, confidence } = input;
  const ref = info.sha && !info.sha.startsWith("local-") ? info.sha : info.branch || "HEAD";
  const isLocal = info.via === "local folder";
  const top = hits.slice(0, input.maxFunctions ?? 5);
  const rows = top.map((h, i) => {
    const loc = isLocal
      ? `\`${h.path}:${h.line}\``
      : `[\`${h.path}:${h.line}\`](${githubUrl(info.repo, ref, h)})`;
    const why = h.reasons.length ? h.reasons.slice(0, 2).join(", ") : "lexical + semantic";
    return `| ${i + 1} | \`${h.qualname}\` | ${loc} | ${why} |`;
  });
  return [
    `### Allfather Bug Localization (\`${stage}\`)`,
    "",
    `**Confidence:** ${confidenceLine(query, confidence)}`,
    "",
    "| # | Function | Location | Signals |",
    "|---:|---|---|---|",
    ...rows,
    "",
    "_Generated locally by [Allfather](https://allfather.dev/)_",
    "",
  ].join("\n");
}
