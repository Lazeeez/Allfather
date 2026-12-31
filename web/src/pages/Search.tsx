import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { Emblem, Seer } from "../components/Emblem.tsx";
import { Bookmarklet } from "../components/Bookmarklet.tsx";
import { PageHero } from "../components/PageHero.tsx";
import { RecentChange } from "../components/RecentChange.tsx";
import { Investigation, type InvestigationHandle } from "../components/Investigation.tsx";
import { investigationKey, sourceReference } from "../lib/investigation.ts";
import { LoadSteps, RuneProgress } from "../components/RuneProgress.tsx";
import { Seg } from "../components/Seg.tsx";
import { githubApi, githubUrl, issueNumber, parseRepo, prNumber } from "../engine/github.ts";
import { feedbackEnabled, newSession, type QuerySource, recordSearch, recordVote } from "../lib/feedback.ts";
import { type Results, useSearchWorker } from "../hooks/useSearchWorker.ts";
import { highlightCode, matchedTerms } from "../lib/highlight.ts";
import { buildAiFixPrompt, buildContextPack, buildGithubComment, type ExportFormat } from "../lib/contextPack.ts";
import { extractTraceback } from "../lib/traceback.ts";
import { detectAnyLanguage } from "../engine/universal.ts";
import { shareCard } from "../lib/shareCard.ts";
import { useFlip } from "../lib/flip.ts";
import { reducedMotion } from "../lib/motion.ts";
import { band, measurable } from "../engine/confidence.ts";
import { href, searchHref, replaceUrl } from "../lib/router.ts";
import { useLazy } from "../lib/lazy.ts";
import { load, save } from "../lib/storage.ts";
import { duration } from "../lib/format.ts";
import type { LocalFileEntry, RankStage, RepoInfo, WireFile, WireHit } from "../worker/protocol.ts";

const PRESETS: Record<string, string[]> = {
  "psf/requests": [
    "redirect drops the Authorization header when switching hosts",
    "proxy credentials are not used for HTTPS requests",
    "timeout is ignored when streaming the response body",
  ],
  "pallets/flask": [
    "url_for fails to build a URL for a blueprint endpoint",
    "session cookie is not set when SESSION_COOKIE_SECURE is enabled",
    "teardown callbacks are not called after an exception",
  ],
  "fastapi/fastapi": [
    "dependency with yield is not cleaned up after an exception",
    "OpenAPI schema is wrong for a response_model with a list of models",
  ],
  "psf/black": ["crash formatting a nested f-string", "magic trailing comma is ignored in a function signature"],
  "axios/axios": [
    "timeoutErrorMessage is ignored and the default timeout message is shown",
    "array params are serialized without brackets in the query string",
    "maxRedirects is ignored and every redirect is followed",
  ],
  "sindresorhus/ky": ["retry ignores the Retry-After header on 429 responses", "beforeRetry hooks are not called when a request times out"],
  "gin-gonic/gin": ["ShouldBindJSON accepts a request body with unknown fields", "the router answers 404 instead of 405 when only the method is wrong"],
  "google/gson": ["a TypeAdapter for a generic List loses the element type", "serializeNulls is ignored for null values inside a Map"],
  "BurntSushi/ripgrep": ["--max-count keeps reading a file after the limit is reached", "--replace drops the line terminator at the end of a match"],
};
export const EXAMPLE_LANGUAGES: Record<string, string> = {
  "pallets/flask": "Python",
  "axios/axios": "JavaScript",
  "sindresorhus/ky": "TypeScript",
  "gin-gonic/gin": "Go",
  "google/gson": "Java",
  "BurntSushi/ripgrep": "Rust",
  "django/django": "Python",
};
const EXAMPLES = Object.keys(EXAMPLE_LANGUAGES);

interface GitIssue {
  number: number;
  title: string;
  body: string | null;
  html_url: string;
  pull_request?: unknown;
}

interface GitPrFile {
  filename: string;
  status: string;
  additions: number;
  deletions: number;
}

interface PrBlast {
  number: string;
  title: string;
  url: string;
  files: GitPrFile[];
  loading: boolean;
  error?: string;
}

function CodeBlock({ hit, terms }: { hit: WireHit; terms: ReadonlySet<string> }) {
  const html = useMemo(() => highlightCode(hit.text, terms, hit.path), [hit.text, terms, hit.path]);
  const n = hit.text.split("\n").length;
  // A class unit omits its methods' lines, so its lines are not contiguous: no line numbers.
  const gutter = hit.kind === "class" ? "" : Array.from({ length: n }, (_, i) => hit.line + i).join("\n");
  return (
    <div class="codewrap" tabIndex={0} role="region" aria-label={`Source of ${hit.qualname}`}>
      <pre class="gutter" aria-hidden="true">{gutter}</pre>
      <pre class="src" dangerouslySetInnerHTML={{ __html: html }} />
    </div>
  );
}

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false; // clipboard blocked: nothing to do
  }
}

/**
 * Why a result ranks where it does: each evidence group's contribution to the ranker's score,
 * against a typical candidate (see explain() in engine/rank.ts). Gold pushes it up, red down.
 */
function WhyBars({ why, rank }: { why: [string, number][]; rank: number }) {
  const top = Math.max(...why.map(([, v]) => Math.abs(v)), 1e-9);
  return (
    <div class="whybox">
      <p class="whybox-title">Why #{rank}? <span>What each kind of evidence added to the ranker's score, compared with a typical candidate</span></p>
      <ul>
        {why.map(([label, v]) => (
          <li key={label} class={v < 0 ? "neg" : ""}>
            <span class="wl">{label}</span>
            <span class="wtrack"><i style={{ width: `${(100 * Math.abs(v)) / top}%` }} /></span>
            <span class="wv">{v >= 0 ? "+" : "−"}{Math.abs(v).toFixed(2)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

interface Rating {
  session: string;
  stage: RankStage;
  issue: string | null;
}

function Vote({ hit, rank, info, rating }: { hit: WireHit; rank: number; info: RepoInfo; rating: Rating }) {
  const [state, setState] = useState<{ session: string; vote: 1 | -1; failed: boolean } | null>(null);
  const current = state?.session === rating.session ? state : null;
  const cast = async (vote: 1 | -1) => {
    setState({ session: rating.session, vote, failed: false });
    const ok = await recordVote({
      repo: info.repo, sha: info.sha, unit: hit.id, rank, vote, stage: rating.stage, issue: rating.issue, session: rating.session,
    });
    if (!ok) setState({ session: rating.session, vote, failed: true });
  };
  return (
    <span class="vote" title="Is this where the fix goes? Allfather records the repository, this function and its rank, never your bug report.">
      <span class="vote-q">{current ? (current.failed ? "Not saved" : "Thanks") : "Right place?"}</span>
      <button type="button" class={`vote-btn${current?.vote === 1 ? " on" : ""}`} aria-pressed={current?.vote === 1} aria-label="Yes, the fix goes here" onClick={() => cast(1)}>👍</button>
      <button type="button" class={`vote-btn${current?.vote === -1 ? " on" : ""}`} aria-pressed={current?.vote === -1} aria-label="No, not here" onClick={() => cast(-1)}>👎</button>
    </span>
  );
}

function HitRow({ hit, rank, info, terms, open, onToggle, rating, onSave, onJumpSymbol }: {
  hit: WireHit; rank: number; info: RepoInfo; terms: readonly string[]; open: boolean; onToggle: () => void; rating: Rating | null; onSave: () => void; onJumpSymbol?: (symbolId: string) => void;
}) {
  const termSet = useMemo(() => new Set(terms), [terms]);
  const matched = useMemo(() => matchedTerms(`${hit.qualname}\n${hit.text}\n${hit.path}`, terms), [hit, terms]);
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    if (await copyText(`${hit.path}:${hit.line}`)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    }
  };
  return (
    <li class={open ? "open" : ""} data-copy={`${hit.path}:${hit.line}`} data-flip={hit.id}>
      <div class="hit-head" role="button" tabIndex={0} aria-expanded={open} onClick={onToggle}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onToggle(); } }}>
        <span class="rank">{rank}</span>
        <span class="hit-main">
          <span class="qual">{hit.qualname.split(".").map((part, i) => <>{i > 0 && <>.<wbr /></>}{part}</>)}</span>
          <span class="path">{hit.path}:{hit.line}</span>
        </span>
        <svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6" /></svg>
      </div>
      <div class="why">
        {hit.before != null && (
          <span class="moved" title="Where the browser ranked it before the GPU reranker re-read the top 50">
            {hit.before > rank ? `↑ from #${hit.before}` : `↓ from #${hit.before}`}
          </span>
        )}
        {hit.reasons.map((r) => <span class="reason" key={r}>{r}</span>)}
        {matched.slice(0, 5).map(([t, c]) => <span class="term" key={t}>{t}{c > 1 ? ` ×${c}` : ""}</span>)}
        <span class="hit-actions">
          <button class="link-btn" type="button" onClick={copy} title="Copy path:line (c)">{copied ? "Copied ✓" : "Copy path"}</button>
          {info.via !== "local folder" && (
            <a class="gh-link" href={githubUrl(info.repo, sourceReference(info), hit)} target="_blank" rel="noopener" title="Open on GitHub (o)">Open on GitHub ↗</a>
          )}
          <button class="link-btn" type="button" disabled={!info.sha || !!info.partial} onClick={onSave}>Add to investigation</button>
          {rating && rank <= 10 && <Vote hit={hit} rank={rank} info={info} rating={rating} />}
        </span>
      </div>
      {open && info.via !== "local folder" && !info.private && <RecentChange repo={info.repo} reference={sourceReference(info)} path={hit.path} />}
      {open && (hit.callers?.length || hit.callees?.length) && (
        <div class="why" aria-label="Call graph neighbors">
          {hit.callers && hit.callers.length > 0 && (
            <>
              <span class="muted small">Callers:</span>
              {hit.callers.slice(0, 4).map((cid) => {
                const label = cid.includes("::") ? cid.split("::")[1] : cid;
                return (
                  <button key={cid} type="button" class="chip" title={`Search caller ${cid}`} onClick={() => onJumpSymbol?.(cid)}>
                    ← {label}
                  </button>
                );
              })}
            </>
          )}
          {hit.callees && hit.callees.length > 0 && (
            <>
              <span class="muted small">Callees:</span>
              {hit.callees.slice(0, 4).map((cid) => {
                const label = cid.includes("::") ? cid.split("::")[1] : cid;
                return (
                  <button key={cid} type="button" class="chip" title={`Search callee ${cid}`} onClick={() => onJumpSymbol?.(cid)}>
                    → {label}
                  </button>
                );
              })}
            </>
          )}
        </div>
      )}
      {open && hit.why && hit.why.length > 0 && <WhyBars why={hit.why} rank={rank} />}
      {open && <CodeBlock hit={hit} terms={termSet} />}
    </li>
  );
}

/** Files from the file ranker when the semantic stage ran; else grouped from the function list. */
function FileRows({ hits, ranked, info }: { hits: WireHit[]; ranked?: WireFile[]; info: RepoInfo }) {
  const files = useMemo(() => {
    if (ranked) return ranked.map((f) => ({ path: f.path, score: f.score, funcs: f.functions, count: f.count }));
    const byPath = new Map<string, { path: string; score: number; funcs: WireHit[]; count: number }>();
    for (const h of hits) {
      const f = byPath.get(h.path) ?? { path: h.path, score: -Infinity, funcs: [], count: 0 };
      f.score = Math.max(f.score, h.score);
      f.funcs.push(h);
      f.count++;
      byPath.set(h.path, f);
    }
    return [...byPath.values()].sort((a, b) => b.score - a.score).slice(0, 10);
  }, [hits, ranked]);
  return (
    <>
      {files.map((f, i) => (
        <li class="file-hit" key={f.path}>
          <div class="hit-head static">
            <span class="rank">{i + 1}</span>
            <span class="hit-main">
              <span class="qual">{f.path}</span>
              <span class="path">{f.count ? `${f.count} candidate function${f.count > 1 ? "s" : ""}` : "named in the issue or close in meaning"}</span>
            </span>
          </div>
          <div class="funcs">
            {f.funcs.slice(0, 4).map((h) => (
              info.via === "local folder"
                ? <span key={h.id} class="muted small">{h.qualname}</span>
                : <a key={h.id} href={githubUrl(info.repo, sourceReference(info), h)} target="_blank" rel="noopener">{h.qualname}</a>
            ))}
          </div>
        </li>
      ))}
    </>
  );
}

/**
 * Results are keyboard-navigable: j/k or arrows move, Enter expands, o opens on GitHub, c
 * copies the path. Ten show at first; the ranker returns up to fifty.
 */
function ResultList({ results, info, view, rating, onSave, onJumpSymbol }: { results: Results; info: RepoInfo; view: "functions" | "files"; rating: Rating | null; onSave: (hit: WireHit, rank: number) => void; onJumpSymbol?: (symbolId: string) => void }) {
  const [opened, setOpened] = useState<{ of: Results | null; ids: Set<string> }>({ of: null, ids: new Set() });
  const [more, setMore] = useState<{ of: Results | null; n: number }>({ of: null, n: 10 });
  const openIds = opened.of === results ? opened.ids : new Set(results.hits.slice(0, 1).map((h) => h.id));
  const shown = more.of === results ? more.n : 10;
  const list = useRef<HTMLOListElement>(null);
  const previous = useRef<Results | null>(null);
  const reranked = !!previous.current && previous.current !== results && previous.current.stage !== results.stage
    && previous.current.terms.join(" ") === results.terms.join(" ");
  useFlip(list, results, reranked);
  useEffect(() => { previous.current = results; }, [results]);
  const onKey = (e: KeyboardEvent) => {
    const heads = [...(list.current?.querySelectorAll<HTMLElement>(".hit-head") ?? [])];
    const at = heads.indexOf(document.activeElement as HTMLElement);
    if (at < 0 || e.ctrlKey || e.metaKey || e.altKey) return;
    const row = heads[at].closest("li");
    const go = (i: number) => heads[Math.max(0, Math.min(heads.length - 1, i))]?.focus();
    if (e.key === "j" || e.key === "ArrowDown") go(at + 1);
    else if (e.key === "k" || e.key === "ArrowUp") go(at - 1);
    else if (e.key === "o") row?.querySelector<HTMLAnchorElement>("a.gh-link")?.click();
    else if (e.key === "c") void copyText(row?.dataset.copy ?? "");
    else return;
    e.preventDefault();
  };
  if (!results.hits.length) {
    return <div class="empty-results">No function matches these words. Try names from the code, an error message or a parameter.</div>;
  }
  if (view === "files") return <ol class="hits"><FileRows hits={results.hits} ranked={results.files} info={info} /></ol>;
  const toggle = (id: string) => {
    const n = new Set(openIds);
    if (n.has(id)) n.delete(id);
    else n.add(id);
    setOpened({ of: results, ids: n });
  };
  const noWordMatched = results.hits.every((h) => h.bm25 <= 0);
  return (
    <>
      {noWordMatched && (
        <p class="note no-match">None of these words appear in the code, so these are only the functions closest in meaning. Try names from the code, an error message or a parameter.</p>
      )}
      <ol class="hits" aria-live="polite" ref={list} onKeyDown={onKey}>
        {results.hits.slice(0, shown).map((h, i) => (
          <HitRow key={h.id} hit={h} rank={i + 1} info={info} terms={results.terms} open={openIds.has(h.id)} onToggle={() => toggle(h.id)} rating={rating} onSave={() => onSave(h, i + 1)} onJumpSymbol={onJumpSymbol} />
        ))}
      </ol>
      {results.hits.length > shown && (
        <button class="btn more" type="button" onClick={() => setMore({ of: results, n: shown + 10 })}>Show more results</button>
      )}
    </>
  );
}

function ServerWait({ since }: { since: number }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const seconds = Math.max(0, Math.round((now - since) / 1000));
  return seconds < 4
    ? <>Re-reading the top 50 with the GPU reranker…</>
    : <>Waking the GPU reranker, {seconds} s. The ranking below is already usable; it updates when the server answers.</>;
}

const Skeleton = () => (
  <ol class="hits" aria-hidden="true">
    {[0, 1, 2].map((i) => <li key={i} class="skeleton"><span /><span /></li>)}
  </ol>
);

/**
 * The search app. It stays mounted while the visitor browses other pages (hidden, not
 * destroyed), so a loaded repository and its results survive a trip to the docs.
 */
export function Search({ active, request }: { active: boolean; request: URLSearchParams }) {
  const w = useSearchWorker();
  const investigation = useRef<InvestigationHandle>(null);
  const queryBox = useRef<HTMLTextAreaElement>(null);
  const lastRequest = useRef<string | null>(null);
  const [repoInput, setRepoInput] = useState(request.get("repo") ?? "");
  const [includeTests, setIncludeTests] = useState(false);
  const [query, setQueryText] = useState(request.get("q") ?? "");
  const [source, setSource] = useState<QuerySource>(request.get("q") != null ? "link" : "typed");
  const [issueUrl, setIssueUrl] = useState<string | null>(null);
  const [issueNote, setIssueNote] = useState<{ text: string; url: string | null } | null>(null);
  const issuePending = useRef(false);
  const setQuery = (text: string | ((q: string) => string), from: QuerySource = "typed", issue: string | null = null) => {
    setQueryText(text);
    setSource(from);
    setIssueUrl(issue);
    if (from !== "link") {
      issuePending.current = false;
      setIssueNote(null);
    }
  };
  const recorded = useRef<Set<string>>(new Set());
  const [semanticOn, setSemanticOn] = useState(true);
  const [serverOn, setServerOn] = useState<boolean>(() => load("gpuRerank", false));
  const [hintDismissed, setHintDismissed] = useState<boolean>(() => load("gpuHintDismissed", false));
  const turnOnServer = (on: boolean) => {
    setServerOn(on);
    save("gpuRerank", on);
  };
  const [view, setView] = useState<"functions" | "files">("functions");
  const [recent, setRecent] = useState<string[]>(() => load("recentRepos", []));
  const [recentQueries, setRecentQueries] = useState<Record<string, string[]>>(() => load("recentQueries", {}));
  const [issues, setIssues] = useState<GitIssue[] | "loading" | string | null>(null);
  const [prBlast, setPrBlast] = useState<PrBlast | null>(null);
  const [copied, setCopied] = useState(false);
  const [packCopied, setPackCopied] = useState<ExportFormat | null>(null);
  const [mcpCopied, setMcpCopied] = useState(false);
  const [cliCopied, setCliCopied] = useState(false);
  const [showToken, setShowToken] = useState(false);
  const [showDaemon, setShowDaemon] = useState(false);
  const [daemonUrl, setDaemonUrl] = useState<string>(() => load("daemonUrl", "http://127.0.0.1:7777"));
  const [daemonState, setDaemonState] = useState<{
    connected: boolean;
    busy: boolean;
    error: string | null;
    repos: string[];
    selectedRepo: string;
    query: string;
    result: {
      stage: string;
      query_ms: number;
      diagnostics?: { confidence?: number | null; confidence_band?: string; guidance?: string };
      hits: { id: string; path: string; qualname: string; start_line: number; end_line: number; score: number; reasons?: string[]; callers?: string[]; callees?: string[] }[];
      co_changes?: { path: string; shared_commits: number; with: string }[];
      related_tests?: { path: string; reasons: string[] }[];
    } | null;
  }>({ connected: false, busy: false, error: null, repos: [], selectedRepo: "", query: "", result: null });
  const [token, setToken] = useState<string>(() => {
    try { return sessionStorage.getItem("allfather_gh_pat") ?? ""; } catch { return ""; }
  });
  const [keepTokenSession, setKeepTokenSession] = useState<boolean>(() => {
    try { return !!sessionStorage.getItem("allfather_gh_pat"); } catch { return false; }
  });
  const updateToken = (next: string, keep = keepTokenSession) => {
    setToken(next);
    try {
      if (keep && next.trim()) sessionStorage.setItem("allfather_gh_pat", next.trim());
      else sessionStorage.removeItem("allfather_gh_pat");
    } catch { /* sessionStorage unavailable */ }
  };
  const folderInput = useRef<HTMLInputElement>(null);
  const localCache = useRef<{ name: string; files: LocalFileEntry[] } | null>(null);
  const dirHandleRef = useRef<unknown>(null);
  const [hasDirHandle, setHasDirHandle] = useState(false);
  const hitSources = useRef<Map<string, string>>(new Map());
  const info = w.info;
  const isLocal = info?.via === "local folder";
  const isPrivate = isLocal || !!info?.private || !!token.trim();
  const [showMap, setShowMap] = useState(false);
  const mapModule = useLazy(() => import("../components/RepoMap.tsx"), showMap);
  const RepoMap = mapModule?.default;
  useEffect(() => {
    if ((showMap || prBlast) && info && !w.map && !info.partial) w.requestMap();
  }, [showMap, prBlast, info, w.map]);
  const loaderShown = w.loading && !info;
  useEffect(() => {
    if (!loaderShown || !active) return;
    const panel = document.querySelector<HTMLElement>("#search-app .loading-panel");
    if (panel && panel.getBoundingClientRect().top > innerHeight - 400) panel.scrollIntoView({ block: "nearest", behavior: reducedMotion() ? "auto" : "smooth" });
  }, [loaderShown, active]);
  const toResult = (path: string) =>
    document.querySelector(`.hits li[data-copy^="${CSS.escape(path)}:"]`)?.scrollIntoView({ behavior: reducedMotion() ? "instant" : "smooth", block: "center" });

  const loadingInput = useRef<string | null>(null);
  const loadedTests = useRef(false);
  const start = (input: string, tests = includeTests) => {
    setIssues(null);
    loadingInput.current = input.trim().toLowerCase();
    loadedTests.current = tests;
    w.load(input, tests, token.trim() || undefined);
  };

  const importIssue = (repoInputText: string, issue: string) => {
    let repo: string;
    try {
      const r = parseRepo(repoInputText);
      repo = `${r.owner}/${r.name}`;
    } catch {
      return;
    }
    const url = `https://github.com/${repo}/issues/${issue}`;
    issuePending.current = true;
    setIssueNote({ text: `Fetching issue #${issue} from GitHub…`, url: null });
    githubApi(`/repos/${repo}/issues/${issue}`, token.trim() || undefined)
      .then((r) => (r.ok ? (r.json() as Promise<GitIssue>) : Promise.reject(new Error(String(r.status)))))
      .then((i) => {
        issuePending.current = false;
        setQuery(`${i.title}\n\n${(i.body ?? "").slice(0, 1500)}`, "issue", i.html_url);
      })
      .catch((err: unknown) => {
        const status = err instanceof Error ? err.message : "";
        const why = status === "403" || status === "429" ? "GitHub's hourly limit for your network is used up"
          : status === "404" ? "it doesn't exist or isn't public"
          : "GitHub couldn't be reached";
        setIssueNote({ text: `Couldn't fetch issue #${issue}: ${why}. Paste its text into the box above:`, url });
      });
  };

  const importPr = (repoInputText: string, pr: string) => {
    let repo: string;
    try {
      const r = parseRepo(repoInputText);
      repo = `${r.owner}/${r.name}`;
    } catch {
      return;
    }
    const url = `https://github.com/${repo}/pull/${pr}`;
    setPrBlast({ number: pr, title: `PR #${pr}`, url, files: [], loading: true });
    Promise.all([
      githubApi(`/repos/${repo}/pulls/${pr}`, token.trim() || undefined).then((r) => (r.ok ? (r.json() as Promise<GitIssue>) : null)),
      githubApi(`/repos/${repo}/pulls/${pr}/files?per_page=50`, token.trim() || undefined).then((r) => (r.ok ? (r.json() as Promise<GitPrFile[]>) : Promise.reject(new Error(String(r.status))))),
    ])
      .then(([meta, files]) => {
        setPrBlast({ number: pr, title: meta?.title || `PR #${pr}`, url: meta?.html_url || url, files, loading: false });
        if (meta && !query.trim()) {
          setQuery(`${meta.title}\n\n${(meta.body ?? "").slice(0, 1200)}`, "issue", meta.html_url);
        }
      })
      .catch((err: unknown) => {
        const status = err instanceof Error ? err.message : "";
        setPrBlast({ number: pr, title: `PR #${pr}`, url, files: [], loading: false, error: `Couldn't fetch PR #${pr} files (HTTP ${status || "network"}).` });
      });
  };

  // A link, the home page or the GitHub bookmarklet asked for a repository, maybe with a query,
  // issue number, or PR number: load it once.
  useEffect(() => {
    const repo = request.get("repo");
    const issue = request.get("issue");
    const pr = request.get("pr");
    const key = `${repo}#${issue ?? ""}#${pr ?? ""}`;
    if (!active || !repo || key === lastRequest.current) return;
    lastRequest.current = key;
    setRepoInput(repo);
    if (request.get("q") != null) setQuery(request.get("q")!, "link");
    start(repo);
    const fromPr = pr && /^\d+$/.test(pr) ? pr : prNumber(repo);
    const fromIssue = issue && /^\d+$/.test(issue) ? issue : issueNumber(repo);
    if (fromPr) importPr(repo, fromPr);
    else if (fromIssue) importIssue(repo, fromIssue);
  }, [active, request]);

  // A repository finished loading: remember it and offer an example query.
  useEffect(() => {
    if (!info || info.via === "local folder" || info.private) return;
    const list = [info.repo, ...recent.filter((r) => r.toLowerCase() !== info.repo.toLowerCase())].slice(0, 6);
    setRecent(list);
    save("recentRepos", list);
    if (!query && !issuePending.current && PRESETS[info.repo]) setQuery(PRESETS[info.repo][0], "preset");
  }, [info]);

  useEffect(() => {
    if (!w.results) return;
    for (const h of w.results.hits) hitSources.current.set(h.id, h.text);
  }, [w.results]);

  const session = useMemo(() => newSession(), [query, info?.repo]);
  const rating: Rating | null = feedbackEnabled && !isPrivate && w.results ? { session, stage: w.results.stage, issue: issueUrl } : null;

  useEffect(() => {
    if (!feedbackEnabled || !info || info.partial || isPrivate || !w.results || !query.trim()) return;
    const stage = w.results.stage;
    const t = setTimeout(() => {
      if (recorded.current.has(session)) return;
      recorded.current.add(session);
      recordSearch(info.repo, source, stage, session);
    }, 4000);
    return () => clearTimeout(t);
  }, [w.results, session, isPrivate]);

  useEffect(() => w.preferGpu(!isPrivate && serverOn && semanticOn), [isPrivate, serverOn, semanticOn]);

  useEffect(() => {
    if (!isPrivate && serverOn && semanticOn && w.serverReady) w.warm();
  }, [w.loading, isPrivate, serverOn, semanticOn, w.serverReady]);

  // Remember recent non-trivial queries per repository in localStorage.
  useEffect(() => {
    if (!info || !query.trim() || query.trim().length < 6) return;
    const repoKey = info.repo;
    const trimmed = query.trim().slice(0, 140);
    const t = setTimeout(() => {
      setRecentQueries((prev) => {
        const cur = prev[repoKey] ?? [];
        const nextList = [trimmed, ...cur.filter((q) => q !== trimmed)].slice(0, 6);
        const next = { ...prev, [repoKey]: nextList };
        save("recentQueries", next);
        return next;
      });
    }, 1500);
    return () => clearTimeout(t);
  }, [query, info?.repo]);

  const connectDaemon = async (urlText = daemonUrl) => {
    const clean = urlText.trim().replace(/\/+$/, "");
    if (!/^http:\/\/(?:127\.0\.0\.1|localhost)(?::\d{1,5})?$/i.test(clean)) {
      setDaemonState((s) => ({ ...s, connected: false, error: "Daemon URL must be http://127.0.0.1:<port> or http://localhost:<port>." }));
      return;
    }
    save("daemonUrl", clean);
    setDaemonState((s) => ({ ...s, busy: true, error: null }));
    try {
      const r = await fetch(`${clean}/health`);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const body = (await r.json()) as { status?: string; repos?: string[] };
      const repos = Array.isArray(body.repos) ? body.repos : [];
      setDaemonState((s) => ({
        ...s,
        connected: true,
        busy: false,
        error: null,
        repos,
        selectedRepo: s.selectedRepo && repos.includes(s.selectedRepo) ? s.selectedRepo : (repos[0] ?? ""),
      }));
    } catch {
      setDaemonState((s) => ({
        ...s,
        connected: false,
        busy: false,
        error: "Could not reach local daemon. Start it with: allfather serve --watch",
      }));
    }
  };

  const runDaemonLocate = async (e?: Event) => {
    e?.preventDefault();
    const q = daemonState.query.trim();
    if (!daemonState.connected || !q) return;
    const clean = daemonUrl.trim().replace(/\/+$/, "");
    setDaemonState((s) => ({ ...s, busy: true, error: null }));
    try {
      const r = await fetch(`${clean}/locate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: q, repo: daemonState.selectedRepo || undefined, top_k: 10 }),
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const data = await r.json();
      setDaemonState((s) => ({ ...s, busy: false, error: null, result: data }));
    } catch (err) {
      setDaemonState((s) => ({
        ...s,
        busy: false,
        error: err instanceof Error ? err.message : "Daemon request failed",
      }));
    }
  };

  // The one place searches start from: typing, chips, the semantic switch and new repositories.
  useEffect(() => {
    if (!info) return;
    const t = setTimeout(() => w.search(query, semanticOn, !isPrivate && serverOn && semanticOn), 250);
    return () => clearTimeout(t);
  }, [query, semanticOn, serverOn, info, isPrivate, w.semanticIndex?.state]); // re-ranks when the semantic index is ready

  // The address bar always holds a shareable link to what is on screen.
  const activeIssueNum = issueUrl ? issueNumber(issueUrl) : null;
  const link = info && !isPrivate
    ? searchHref(
        { repo: info.repo, issue: activeIssueNum || undefined, pr: prBlast?.number || undefined },
        query.trim().slice(0, 500) || undefined,
      )
    : href("search");
  useEffect(() => {
    if (active && info && !isPrivate) replaceUrl(link);
  }, [active, link, isPrivate]);

  // "/" jumps to the search box, as on GitHub.
  useEffect(() => {
    if (!active) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "/" || /^(INPUT|TEXTAREA|SELECT)$/.test((document.activeElement as HTMLElement | null)?.tagName ?? "")) return;
      e.preventDefault();
      (queryBox.current ?? document.getElementById("repo-input"))?.focus();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [active]);

  const submit = (e: Event) => {
    e.preventDefault();
    if (!repoInput.trim()) return;
    const issue = issueNumber(repoInput);
    const pr = prNumber(repoInput);
    if (w.loading && repoInput.trim().toLowerCase() === loadingInput.current) return;
    try {
      const r = parseRepo(repoInput);
      const same = info && `${r.owner}/${r.name}`.toLowerCase() === info.repo.toLowerCase() && !r.ref;
      if (same && !w.loading && loadedTests.current === includeTests) {
        if (pr) importPr(repoInput, pr);
        else if (issue) importIssue(repoInput, issue);
        return queryBox.current?.focus();
      }
    } catch {
      /* invalid input: the loader explains */
    }
    setQuery("");
    setPrBlast(null);
    start(repoInput);
    if (pr) importPr(repoInput, pr);
    else if (issue) importIssue(repoInput, issue);
  };

  const onQueryInput = (text: string) => {
    setQuery(text);
    const link = text.trim().match(/^https?:\/\/(?:www\.)?github\.com\/([\w.-]+\/[\w.-]+)\/(issues|pull)\/(\d+)\S*$/i);
    if (!link) return;
    const [, repo, kind, number] = link;
    if (!info || repo.toLowerCase() !== info.repo.toLowerCase()) {
      setRepoInput(repo);
      start(repo);
    }
    if (kind.toLowerCase() === "pull") importPr(repo, number);
    else importIssue(repo, number);
  };

  const pick = (name: string) => {
    localCache.current = null;
    dirHandleRef.current = null;
    setHasDirHandle(false);
    setRepoInput(name);
    setQuery("");
    start(name);
  };

  const LOCAL_SKIP_DIR = /(^|\/)(\.git|node_modules|\.?venv\d*|virtualenv|dist|build|out|target|__pycache__|\.cache|coverage|vendor)(\/|$)/i;

  const readLocalCandidates = async (candidates: { file: File; path: string }[]): Promise<LocalFileEntry[]> => {
    const entries: LocalFileEntry[] = [];
    const batch = candidates.slice(0, 6000);
    for (let i = 0; i < batch.length; i += 32) {
      const slice = batch.slice(i, i + 32);
      const read = await Promise.all(
        slice.map(async (c) => {
          try {
            const text = await c.file.text();
            return text.includes("\0") ? null : { path: c.path, text, size: c.file.size };
          } catch {
            return null;
          }
        }),
      );
      for (const item of read) if (item) entries.push(item);
      await new Promise((r) => setTimeout(r, 0));
    }
    return entries;
  };

  const loadDirectoryHandle = async (handle: unknown, tests = includeTests) => {
    type FsEntry = { kind: "file" | "directory"; name: string; getFile?: () => Promise<File>; values?: () => AsyncIterable<FsEntry> };
    const root = handle as FsEntry;
    const candidates: { file: File; path: string }[] = [];
    const walk = async (dir: FsEntry, prefix: string) => {
      if (!dir.values || candidates.length >= 6000) return;
      for await (const entry of dir.values()) {
        if (candidates.length >= 6000) break;
        const rel = prefix ? `${prefix}/${entry.name}` : entry.name;
        if (entry.kind === "directory") {
          if (LOCAL_SKIP_DIR.test(rel)) continue;
          await walk(entry, rel);
        } else if (entry.kind === "file" && entry.getFile) {
          if (LOCAL_SKIP_DIR.test(rel) || detectAnyLanguage(rel, true) === null) continue;
          try {
            const file = await entry.getFile();
            if (file.size <= 1_000_000) candidates.push({ file, path: rel });
          } catch { /* skip unreadable file */ }
        }
      }
    };
    await walk(root, "");
    const entries = await readLocalCandidates(candidates);
    const folderName = root.name || "workspace";
    localCache.current = { name: folderName, files: entries };
    setIssues(null);
    setRepoInput(`local/${folderName}`);
    w.loadLocal(folderName, entries, tests);
  };

  const pickLocalFolder = async () => {
    const picker = (window as Window & { showDirectoryPicker?: (opts?: { mode?: string }) => Promise<unknown> }).showDirectoryPicker;
    if (typeof picker === "function") {
      try {
        const handle = await picker({ mode: "read" });
        dirHandleRef.current = handle;
        setHasDirHandle(true);
        await loadDirectoryHandle(handle);
      } catch (err) {
        if ((err as DOMException)?.name === "AbortError") return;
        folderInput.current?.click();
      }
      return;
    }
    folderInput.current?.click();
  };

  const openLocalFolder = async (fileList: FileList | null) => {
    if (!fileList || !fileList.length) return;
    dirHandleRef.current = null;
    setHasDirHandle(false);
    const firstRel = (fileList[0] as File & { webkitRelativePath?: string }).webkitRelativePath || fileList[0].name;
    const folderName = firstRel.includes("/") ? firstRel.split("/")[0] : "workspace";
    const candidates: { file: File; path: string }[] = [];
    for (let i = 0; i < fileList.length; i++) {
      const f = fileList[i];
      const rawRel = ((f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name).replace(/\\/g, "/");
      const rel = rawRel.includes("/") ? rawRel.slice(rawRel.indexOf("/") + 1) : rawRel;
      if (!rel || LOCAL_SKIP_DIR.test(rel) || f.size > 1_000_000 || detectAnyLanguage(rel, true) === null) continue;
      candidates.push({ file: f, path: rel });
    }
    const entries = await readLocalCandidates(candidates);
    localCache.current = { name: folderName, files: entries };
    setIssues(null);
    setRepoInput(`local/${folderName}`);
    w.loadLocal(folderName, entries, includeTests);
    if (folderInput.current) folderInput.current.value = "";
  };

  const copyExport = async (format: ExportFormat) => {
    if (!info || !w.results || !w.results.hits.length) return;
    const payload = {
      info,
      query,
      stage: w.results.stage,
      hits: w.results.hits,
      files: w.results.files,
      confidence: w.results.confidence,
    };
    const text =
      format === "prompt"
        ? buildAiFixPrompt(payload)
        : format === "github"
          ? buildGithubComment(payload)
          : buildContextPack(payload);
    if (await copyText(text)) {
      setPackCopied(format);
      setTimeout(() => setPackCopied((prev) => (prev === format ? null : prev)), 1800);
    }
  };

  const trace = useMemo(() => extractTraceback(query), [query]);
  const repoFilePaths = useMemo(() => new Set((w.map ?? []).map(([p]) => p)), [w.map]);
  const traceInRepo = (file: string, basename: string) => {
    if (repoFilePaths.has(file)) return true;
    for (const p of repoFilePaths) {
      if (p.endsWith(`/${basename}`) || p === basename) return true;
    }
    return false;
  };

  const insertFilter = (token: string) => {
    setQuery((prev) => {
      const trimmed = prev.trim();
      if (trimmed.includes(token)) return prev;
      return trimmed ? `${token} ${trimmed}` : token;
    }, "typed");
    requestAnimationFrame(() => {
      const el = queryBox.current;
      if (!el) return;
      el.focus();
      if (token === "/regex/") {
        el.setSelectionRange(1, 6);
      } else {
        el.setSelectionRange(token.length, token.length);
      }
    });
  };

  const copyMcpSetup = async () => {
    if (await copyText("uvx allfather init --rules")) {
      setMcpCopied(true);
      setTimeout(() => setMcpCopied(false), 1800);
    }
  };

  const copyCliQuery = async () => {
    const clean = query.trim().replace(/\s+/g, " ").replace(/"/g, '\\"').slice(0, 240);
    const cmd = clean ? `uvx allfather locate "${clean}" --path .` : "uvx allfather doctor --path .";
    if (await copyText(cmd)) {
      setCliCopied(true);
      setTimeout(() => setCliCopied(false), 1800);
    }
  };

  const fetchIssues = async () => {
    if (!info) return;
    setIssues("loading");
    try {
      // Bug reports first; many projects label them "bug". Otherwise any open issue.
      const get = async (labels: string) => {
        const r = await githubApi(`/repos/${info.repo}/issues?state=open&per_page=30&sort=comments${labels}`, token.trim() || undefined);
        if (!r.ok) throw new Error(r.status === 403 || r.status === 429 ? "GitHub's hourly limit for your network is used up; try again later." : `GitHub answered HTTP ${r.status}.`);
        return ((await r.json()) as GitIssue[]).filter((i) => !i.pull_request);
      };
      let real = await get("&labels=bug");
      if (real.length < 3) real = [...real, ...(await get("")).filter((i) => !real.some((b) => b.number === i.number))];
      real = real.slice(0, 6);
      setIssues(real.length ? real : "This repository has no open issues.");
    } catch (err) {
      setIssues(err instanceof TypeError ? "Couldn't reach GitHub." : err instanceof Error ? err.message : String(err));
    }
  };

  const [carding, setCarding] = useState<"" | "busy" | "shared" | "downloaded" | "failed">("");
  const STAGE_TEXT: Record<string, string> = {
    server: "Ranked in the browser, re-read by Allfather's fine-tuned reranker on a GPU",
    rerank: "Ranked in the browser, reranked by a small language model",
    semantic: "Ranked in the browser by keywords and meaning",
    instant: "Ranked in the browser by keywords and the learned ranker",
  };
  const card = async () => {
    if (!w.results || !info) return;
    setCarding("busy");
    try {
      const done = await shareCard(
        { repo: info.repo, query, hits: w.results.hits.slice(0, 3), stage: STAGE_TEXT[w.results.stage] ?? "", site: location.host || "allfather.dev" },
        `${location.origin}${link}`,
      );
      setCarding(done);
    } catch {
      setCarding("failed");
    }
    setTimeout(() => setCarding(""), 2200);
  };

  const share = async () => {
    try {
      await navigator.clipboard.writeText(`${location.origin}${link}`);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      /* clipboard blocked: the address bar still has the link */
    }
  };

  const prImpactedCallers = useMemo(() => {
    if (!prBlast || !prBlast.files.length || !w.mapEdges) return [];
    const changedSet = new Set(prBlast.files.map((f) => f.filename));
    const counts = new Map<string, { path: string; targets: string[]; edges: number }>();
    for (const [from, to, count] of w.mapEdges) {
      if (!changedSet.has(to) || changedSet.has(from)) continue;
      const entry = counts.get(from) ?? { path: from, targets: [], edges: 0 };
      if (!entry.targets.includes(to)) entry.targets.push(to);
      entry.edges += count;
      counts.set(from, entry);
    }
    return [...counts.values()].sort((a, b) => b.edges - a.edges || a.path.localeCompare(b.path)).slice(0, 12);
  }, [prBlast, w.mapEdges]);

  const chips = [...recent.slice(0, 3), ...EXAMPLES.filter((e) => !recent.some((r) => r.toLowerCase() === e.toLowerCase()))].slice(0, 10);
  const semanticStatus = w.semantic ? `${w.semantic}${w.backend && w.semantic.startsWith("Reranked") ? ` · ${w.backend === "webgpu" ? "GPU" : "CPU"}` : ""}` : "";

  return (
    <div class="container app" id="search-app">
      <PageHero kicker="Search" title="Search a repository">
        <p>Search any GitHub repository (public or private with your own token) or open a local folder in any programming language—Tree-sitter AST for Python, JavaScript, TypeScript, Go, Java and Rust plus a zero-dependency structural parser for 45+ more languages, ranked in this tab.<span class="phone-hide">{import.meta.env.VITE_RERANK_SERVER
          ? " Local folders and private-token repos never leave this tab. For public GitHub repos, an optional GPU reranker can re-read the top 50 functions if you switch it on."
          : " The search runs entirely in this tab: your code and bug report never leave your device."}</span></p>
      </PageHero>

      <form class="card frame repo-card" onSubmit={submit}>
        <label class="field-label" for="repo-input">Repository</label>
        <div class="input-row">
          <input id="repo-input" type="text" value={repoInput} onInput={(e) => setRepoInput(e.currentTarget.value)}
            placeholder="owner/name or a GitHub link" autoComplete="off" spellcheck={false} />
          <button class="btn primary" type="submit" disabled={!repoInput.trim()}>{w.loading && repoInput.trim().toLowerCase() === loadingInput.current ? <><Seer size="sm" />Loading…</> : "Load"}</button>
          <button class="btn" type="button" onClick={() => void pickLocalFolder()} title="Index a local or private repository folder completely offline in this tab">Open local folder</button>
          {isLocal && hasDirHandle && (
            <button class="btn" type="button" disabled={w.loading} onClick={() => dirHandleRef.current && void loadDirectoryHandle(dirHandleRef.current)} title="Re-read modified files from the opened local folder">Refresh folder</button>
          )}
          <input ref={folderInput} type="file" hidden multiple {...({ webkitdirectory: "", directory: "" } as Record<string, string>)} onChange={(e) => void openLocalFolder(e.currentTarget.files)} />
        </div>
        <div class="row-between">
          <div class="chips">
            {chips.map((name) => (
              <button key={name} class={`chip${recent.includes(name) ? " recent" : ""}`} type="button" onClick={() => pick(name)}
                title={recent.includes(name) ? "Recently searched" : undefined}>
                {name}{EXAMPLE_LANGUAGES[name] && <span class="chip-lang">{EXAMPLE_LANGUAGES[name]}</span>}
              </button>
            ))}
          </div>
          <span class="toolbar-links">
            <button class={`link-btn${daemonState.connected ? " on" : ""}`} type="button" aria-expanded={showDaemon} onClick={() => setShowDaemon(!showDaemon)}
              title="Connect to a local `allfather serve --watch` daemon on 127.0.0.1 for massive private monorepos with Epzero HNSW and Git history">
              {daemonState.connected ? "Local daemon ✓" : "Local daemon"}
            </button>
            <button class={`link-btn${token.trim() ? " on" : ""}`} type="button" aria-expanded={showToken} onClick={() => setShowToken(!showToken)}>
              {token.trim() ? "Private token ✓" : "Private repo token"}
            </button>
            <label class="switch">
              <input type="checkbox" checked={includeTests} onChange={(e) => {
                const tests = e.currentTarget.checked;
                setIncludeTests(tests);
                if (info && !w.loading) {
                  if (isLocal && dirHandleRef.current) void loadDirectoryHandle(dirHandleRef.current, tests);
                  else if (isLocal && localCache.current) w.loadLocal(localCache.current.name, localCache.current.files, tests);
                  else start(repoInput.trim() || info.repo, tests);
                }
              }} />
              <span class="track" aria-hidden="true" />Include tests
            </label>
          </span>
        </div>
        {showDaemon && (
          <div class="daemon-panel" style={{ marginTop: "0.75rem" }}>
            <div class="input-row">
              <input
                type="text"
                value={daemonUrl}
                onInput={(e) => setDaemonUrl(e.currentTarget.value)}
                placeholder="http://127.0.0.1:7777"
                autoComplete="off"
                spellcheck={false}
                aria-label="Local Allfather daemon URL"
              />
              <button class="btn primary" type="button" disabled={daemonState.busy} onClick={() => void connectDaemon()}>
                {daemonState.busy ? "Connecting…" : daemonState.connected ? "Reconnect" : "Connect"}
              </button>
            </div>
            <p class="muted small" style={{ marginTop: "0.35rem" }}>
              Run <code>allfather serve --watch</code> locally to search huge private monorepos with Epzero HNSW, trigram regex, and Git co-change—zero code leaves your machine.
            </p>
            {daemonState.error && <p class="note error">{daemonState.error}</p>}
            {daemonState.connected && (
              <div style={{ marginTop: "0.6rem" }}>
                <div class="row-between" style={{ marginBottom: "0.45rem" }}>
                  <span class="daemon-badge"><span class="daemon-dot" aria-hidden="true" />Connected ({daemonState.repos.length} repo{daemonState.repos.length === 1 ? "" : "s"})</span>
                  <div class="chips">
                    {daemonState.repos.map((r) => (
                      <button key={r} type="button" class={`chip${daemonState.selectedRepo === r ? " accent" : ""}`}
                        onClick={() => setDaemonState((s) => ({ ...s, selectedRepo: r }))}>{r}</button>
                    ))}
                  </div>
                </div>
                <div class="input-row">
                  <input
                    type="text"
                    value={daemonState.query}
                    onInput={(e) => setDaemonState((s) => ({ ...s, query: e.currentTarget.value }))}
                    onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); void runDaemonLocate(); } }}
                    placeholder="Describe a bug to locate via your local daemon…"
                    aria-label="Local daemon bug report"
                  />
                  <button class="btn" type="button" disabled={daemonState.busy || !daemonState.query.trim()} onClick={() => void runDaemonLocate()}>
                    Locate locally
                  </button>
                </div>
                {daemonState.result && (
                  <div style={{ marginTop: "0.65rem" }}>
                    <p class="small muted">
                      Stage: <b>{daemonState.result.stage}</b> · {daemonState.result.query_ms} ms
                      {daemonState.result.diagnostics?.guidance ? ` · ${daemonState.result.diagnostics.guidance}` : ""}
                    </p>
                    <ol class="hits" style={{ marginTop: "0.45rem" }}>
                      {daemonState.result.hits.slice(0, 8).map((h, i) => (
                        <li key={h.id} class="file-hit">
                          <div class="hit-head static">
                            <span class="rank">{i + 1}</span>
                            <span class="hit-main">
                              <span class="qual">{h.qualname}</span>
                              <span class="path">{h.path}:{h.start_line}-{h.end_line}</span>
                            </span>
                          </div>
                        </li>
                      ))}
                    </ol>
                  </div>
                )}
              </div>
            )}
          </div>
        )}
        {showToken && (
          <div class="token-panel" style={{ marginTop: "0.75rem" }}>
            <div class="input-row">
              <input
                type="password"
                value={token}
                onInput={(e) => updateToken(e.currentTarget.value)}
                placeholder="GitHub fine-grained PAT (Contents: Read-only)"
                autoComplete="off"
                spellcheck={false}
                aria-label="GitHub personal access token"
              />
              {token && <button class="btn" type="button" onClick={() => updateToken("", false)}>Clear</button>}
            </div>
            <div class="row-between" style={{ marginTop: "0.35rem" }}>
              <span class="muted small">Sent only from your browser directly to <code>api.github.com</code>. Never sent to Allfather servers, proxies, or IndexedDB cache.</span>
              <label class="small muted">
                <input type="checkbox" checked={keepTokenSession} onChange={(e) => {
                  const keep = e.currentTarget.checked;
                  setKeepTokenSession(keep);
                  updateToken(token, keep);
                }} /> Keep for this tab session
              </label>
            </div>
          </div>
        )}
        {w.status && (
          <div class="progress">
            <div class="progress-row">
              {w.loading && <RuneProgress size="sm" fraction={w.status.fraction} label={w.status.text} />}
              <div class={`progress-text${w.status.error ? " error" : ""}`} role="status" aria-live="polite">{w.status.text}</div>
              {w.loading && <button class="link-btn push" type="button" onClick={w.cancel}>Cancel</button>}
            </div>
          </div>
        )}
      </form>

      {!info && !w.loading && (
        <div class="empty-state">
          <Emblem class="empty-emblem" />
          <h2>Start with a repository</h2>
          <p>Type <code>owner/name</code>, paste a GitHub link, or pick one above. Big projects take a few seconds the first time; after that they load from your browser's cache.</p>
          <Bookmarklet />
        </div>
      )}
      {w.loading && !info && (
        <div class="loading-panel">
          <RuneProgress fraction={w.status?.fraction} label={w.status?.text} phase={w.status?.phase} />
          <p class="loading-caption" aria-hidden="true">
            <b>Gathering the code</b>
            {w.status?.text}
          </p>
          <LoadSteps fraction={w.status?.fraction} phase={w.status?.phase} />
        </div>
      )}

      {info && (
        <>
          <div class="repo-summary">
            <span class="repo-pill"><b>{info.repo}</b>{info.scope ? <> / {info.scope}</> : null} · {info.branch === "HEAD" ? "default branch" : info.branch}</span>
            {!info.partial && <span>{info.units.toLocaleString()} functions and classes in {info.files.toLocaleString()} files</span>}
            {info.partial ? (
              <span class="note live">Still loading: searching the {info.partial.filesDone.toLocaleString()}{info.partial.filesTotal ? ` of ${info.partial.filesTotal.toLocaleString()}` : ""} files parsed so far. Results refresh when it finishes.</span>
            ) : (
              <span class="muted">{info.fromCache ? "from your browser's cache" : `ready in ${duration(info.timings.loadMs)}`}</span>
            )}
            {!info.partial && w.semanticIndex && (
              <span class="muted" title="Every function embedded with a static code model, for search by meaning">
                {w.semanticIndex.state === "building" ? <Seer size="sm" text="building the semantic index…" /> : w.semanticIndex.state === "ready" ? `semantic index ready in ${duration(w.semanticIndex.ms)}` : "semantic index unavailable"}
              </span>
            )}
            {info.notes.map((n) => <span class="note" key={n}>{n}</span>)}
          </div>

          <div class="card frame query-card">
            <label class="field-label" for="demo-query">Bug report</label>
            <textarea ref={queryBox} id="demo-query" value={query} onInput={(e) => onQueryInput(e.currentTarget.value)}
              onFocus={() => serverOn && semanticOn && w.serverReady && w.warm()}
              rows={Math.min(10, Math.max(3, query.split("\n").length))}
              placeholder="Paste an issue or a stack trace, or describe what goes wrong… (press / to focus)" aria-label="Bug report" />
            {issueNote && (
              <p class="note issue-note" role="status">
                {issueNote.text}
                {issueNote.url && <> <a href={issueNote.url} target="_blank" rel="noopener">open the issue on GitHub ↗</a></>}
              </p>
            )}
            {(trace.errorType || trace.frames.length > 0) && (
              <div class="trace-bar" role="status" aria-label="Detected stack trace">
                <span class="trace-label">Stack trace detected</span>
                {trace.errorType && <span class="trace-error">{trace.errorType}</span>}
                {trace.frames.map((f) => {
                  const matched = traceInRepo(f.file, f.basename);
                  const filter = f.symbol ? `path:${f.basename} sym:${f.symbol.split(".").pop()}` : `path:${f.basename}`;
                  return (
                    <button
                      key={`${f.file}:${f.line ?? ""}:${f.symbol ?? ""}`}
                      type="button"
                      class={`chip${matched ? " accent" : ""}`}
                      title={`Filter results to ${f.file}${f.line ? `:${f.line}` : ""}${matched ? " (matched in repo)" : ""}`}
                      onClick={() => setQuery(`${filter} ${query.trim()}`, "typed")}
                    >
                      {f.basename}{f.line ? `:${f.line}` : ""}{f.symbol ? ` · ${f.symbol}` : ""}{matched ? " ✓" : ""}
                    </button>
                  );
                })}
              </div>
            )}
            <div class="chips">
              {(PRESETS[info.repo] ?? []).map((ex) => <button key={ex} class="chip preset" type="button" title={ex} onClick={() => setQuery(ex, "preset")}>{ex}</button>)}
              {!isLocal && issues == null && <button class="chip accent" type="button" onClick={fetchIssues}>Use an open issue from {info.repo}</button>}
              {issues === "loading" && <span class="muted small">Fetching open issues…</span>}
              {typeof issues === "string" && issues !== "loading" && <span class="muted small">{issues}</span>}
              {Array.isArray(issues) && issues.map((i) => (
                <button key={i.number} class="chip issue" type="button" title={i.html_url}
                  onClick={() => setQuery(`${i.title}\n\n${(i.body ?? "").slice(0, 1500)}`, "issue", i.html_url)}>#{i.number} {i.title}</button>
              ))}
            </div>
            <div class="chips" aria-label="Structured search filters">
              <span class="muted small">Filters:</span>
              {([
                ["lang:", "Filter by language (e.g. lang:py, lang:ts, lang:cpp)"],
                ["path:", "Filter by file path substring (e.g. path:src/auth)"],
                ["sym:", "Filter by symbol/function name (e.g. sym:verify)"],
                ["/regex/", "Match code with a regular expression"],
              ] as const).map(([tok, tip]) => (
                <button key={tok} class="chip" type="button" title={tip} onClick={() => insertFilter(tok)}>{tok}</button>
              ))}
            </div>
            {(recentQueries[info.repo] ?? []).length > 0 && (
              <div class="chips" aria-label="Recent queries">
                <span class="muted small">Recent:</span>
                {(recentQueries[info.repo] ?? []).map((rq) => (
                  <button key={rq} class="chip recent" type="button" title={rq} onClick={() => setQuery(rq, "preset")}>
                    {rq.length > 48 ? `${rq.slice(0, 48)}…` : rq}
                  </button>
                ))}
                <button class="link-btn" type="button" onClick={() => {
                  setRecentQueries((prev) => {
                    const next = { ...prev };
                    delete next[info.repo];
                    save("recentQueries", next);
                    return next;
                  });
                }}>Clear</button>
              </div>
            )}
            <div class="toolbar">
              <Seg small label="Result granularity" value={view} onChange={setView} options={[["functions", "Functions"], ["files", "Files"]] as const} />
              <label class="switch" hidden={!w.stages?.rerank} title="Re-read the top candidates with a small language model (downloaded once, then cached)">
                <input type="checkbox" checked={semanticOn} onChange={(e) => setSemanticOn(e.currentTarget.checked)} />
                <span class="track" aria-hidden="true" />Language-model rerank
              </label>
              <label class="switch" hidden={isPrivate || !w.stages?.rerank || !w.serverReady || !semanticOn}
                title="Send the bug report and the top 50 functions to Allfather's GPU server, where its fine-tuned reranker re-reads them">
                <input type="checkbox" checked={serverOn} onChange={(e) => turnOnServer(e.currentTarget.checked)} />
                <span class="track" aria-hidden="true" />GPU reranker
              </label>
              <span class="toolbar-links push">
                <button class={`link-btn${showMap ? " on" : ""}`} type="button" aria-pressed={showMap} onClick={() => setShowMap(!showMap)}
                  title="The repository as a tree, with the results lit up">{showMap ? "Hide the map" : "Show the map"}</button>
                <button class="link-btn" type="button" onClick={() => void copyMcpSetup()} title="Copy 1-line CLI command to configure Allfather MCP in Claude Code, Cursor, VS Code, Codex, and Windsurf">
                  {mcpCopied ? "MCP command copied ✓" : "Copy MCP setup"}
                </button>
                {query.trim() && (
                  <button class="link-btn" type="button" onClick={() => void copyCliQuery()} title="Copy equivalent offline CLI command for your local checkout">
                    {cliCopied ? "CLI copied ✓" : "Copy CLI"}
                  </button>
                )}
                {w.results && w.results.hits.length > 0 && (
                  <>
                    <button class="link-btn" type="button" onClick={() => void copyExport("prompt")} title="Copy a ready-to-paste bug-fix prompt for Claude, ChatGPT, or Cursor with minimal-token code snippets">
                      {packCopied === "prompt" ? "AI prompt copied ✓" : "Copy AI prompt"}
                    </button>
                    <button class="link-btn" type="button" onClick={() => void copyExport("pack")} title="Copy top candidates, calibrated confidence, and source snippets as a Markdown context pack">
                      {packCopied === "pack" ? "Context pack copied ✓" : "Copy context pack"}
                    </button>
                    <button class="link-btn" type="button" onClick={() => void copyExport("github")} title="Copy a concise Markdown table with clickable GitHub line links for an issue or PR comment">
                      {packCopied === "github" ? "GH comment copied ✓" : "Copy GH comment"}
                    </button>
                  </>
                )}
                {!isPrivate && <button class="link-btn" type="button" onClick={share}>{copied ? "Link copied ✓" : "Copy link"}</button>}
                {w.results && w.results.hits.length > 0 && (
                  <button class="link-btn" type="button" onClick={card} disabled={carding === "busy"} title="An image of these results to post or send">
                    {carding === "busy" ? "Drawing…" : carding === "downloaded" ? "Card saved ✓" : carding === "shared" ? "Shared ✓" : carding === "failed" ? "Couldn't draw it" : "Share card"}
                  </button>
                )}
              </span>
            </div>
          </div>

          <div class="result-meta">
            <p class="status-line" role="status" aria-live="polite">{semanticStatus.includes("…") && <Seer size="sm" />} {semanticStatus}</p>
            {w.server && <p class="status-line" role="status" aria-live="polite">{w.server.endsWith("…") && <Seer size="sm" />} {w.server.endsWith("…") && w.serverSince ? <ServerWait since={w.serverSince} /> : w.server}</p>}
            {w.results?.confidence != null && (measurable(query)
              ? <Confidence p={w.results.confidence} gpu={w.results.stage === "server"} uncalibrated={w.results.confidenceUncalibrated} />
              : <p class="confidence low"><b>Too short to estimate</b> · reports this brief are outside what the confidence estimate was measured on. Adding the error message, a stack trace or what you expected to happen gives it more to go on.</p>)}
            {w.results && query.trim() && !isPrivate && w.serverReady && w.stages?.rerank && semanticOn && !serverOn && !hintDismissed && (
              <GpuHint unsure={w.results.confidence != null && measurable(query) && band(w.results.confidence) !== "high"}
                onEnable={() => turnOnServer(true)} onDismiss={() => { setHintDismissed(true); save("gpuHintDismissed", true); }} />
            )}
            {w.results && (
              <p class="tokens">
                {(w.results.stage === "instant" || w.results.stage === "semantic") && `${w.results.stage === "semantic" ? "Semantic" : "Instant"} ranking of ${info.units.toLocaleString()} functions in ${w.results.ms.toFixed(0)} ms · `}
                {w.results.filters && w.results.filters.length > 0 && (
                  <>filters: {w.results.filters.map((f) => <span key={f} class="reason">{f}</span>)} · </>
                )}
                {w.results.terms.length > 0 && <>terms: {w.results.terms.slice(0, 24).map((t) => <span key={t}>{t}</span>)}</>}
              </p>
            )}
          </div>
          {prBlast && (
            <section class="card frame" aria-label="PR blast radius" style={{ marginBottom: "1rem" }}>
              <div class="row-between">
                <div>
                  <span class="field-label">PR #{prBlast.number} Blast Radius</span>
                  <p style={{ margin: "0.2rem 0 0" }}>
                    <b>{prBlast.title}</b>{" "}
                    <a href={prBlast.url} target="_blank" rel="noopener">Open PR ↗</a>
                  </p>
                </div>
                <button class="link-btn" type="button" onClick={() => setPrBlast(null)}>Dismiss</button>
              </div>
              {prBlast.loading && <p class="muted small">Fetching PR diff files…</p>}
              {prBlast.error && <p class="note error">{prBlast.error}</p>}
              {!prBlast.loading && !prBlast.error && (
                <>
                  <p class="small muted" style={{ marginTop: "0.5rem" }}>
                    {prBlast.files.length} changed file{prBlast.files.length === 1 ? "" : "s"} · {prImpactedCallers.length} downstream caller file{prImpactedCallers.length === 1 ? "" : "s"} detected in the client call graph
                  </p>
                  <div class="chips" style={{ marginTop: "0.4rem" }}>
                    {prBlast.files.slice(0, 10).map((f) => (
                      <button key={f.filename} type="button" class="chip" title={`${f.status} (+${f.additions}/-${f.deletions})`} onClick={() => setQuery(`path:${f.filename}`, "typed")}>
                        {f.filename} <span class="chip-lang">+{f.additions}/−{f.deletions}</span>
                      </button>
                    ))}
                  </div>
                  {prImpactedCallers.length > 0 && (
                    <div class="chips" style={{ marginTop: "0.45rem" }}>
                      <span class="muted small">Impacted callers:</span>
                      {prImpactedCallers.map((c) => (
                        <button key={c.path} type="button" class="chip accent" title={`Calls modified files: ${c.targets.join(", ")}`} onClick={() => setQuery(`path:${c.path}`, "typed")}>
                          ← {c.path}
                        </button>
                      ))}
                    </div>
                  )}
                </>
              )}
            </section>
          )}
          {showMap && (
            RepoMap && w.map ? <RepoMap files={w.map} hits={[...(prBlast ? prBlast.files.map((f) => f.filename) : []), ...prImpactedCallers.map((c) => c.path), ...(w.results?.hits.slice(0, 10).map((h) => h.path) ?? [])].slice(0, 15)} edges={w.mapEdges} onPick={toResult} />
              : <p class="muted small">{info.partial ? "The map is drawn once the repository finishes loading." : "Drawing the map…"}</p>
          )}
          {!info.partial && info.sha && <Investigation key={investigationKey(info)} ref={investigation} info={info} sourceOf={(id) => hitSources.current.get(id)} />}
          {w.results ? (
            <ResultList
              results={w.results}
              info={info}
              view={view}
              rating={rating}
              onSave={(hit, rank) => investigation.current?.add(hit, rank, w.results!.stage, query)}
              onJumpSymbol={(sid) => {
                const [p, qn] = sid.split("::");
                setQuery(qn ? `path:${p} sym:${qn}` : sid, "typed");
              }}
            />
          ) : query.trim() ? <Skeleton /> : null}
          <p class="kbd-bar" aria-label="Keyboard shortcuts">
            <span><kbd>/</kbd> focus search</span>
            <span><kbd>j</kbd>/<kbd>k</kbd> move</span>
            <span><kbd>Enter</kbd> expand code</span>
            <span><kbd>c</kbd> copy path</span>
            <span><kbd>o</kbd> open GitHub</span>
            <span><kbd>Ctrl</kbd>+<kbd>K</kbd> command palette</span>
          </p>
          <p class="fineprint">
            How accurate is this? <a href={href("benchmarks")}>See the benchmarks</a>.
            {feedbackEnabled && " I count searches by repository, and 👍/👎 records the function you rated and its rank. If it came from a public GitHub issue, I keep that issue's link with your vote."}
            {w.serverReady && semanticOn && serverOn
              ? " With the GPU reranker on, each search sends your bug report and the top 50 functions to my server to be scored, each time you pause typing; I keep only the scores, for a day, under a hash of the request. Otherwise the report stays in this tab."
              : " Your bug report never leaves this tab."}
          </p>
        </>
      )}
    </div>
  );
}

function GpuHint({ unsure, onEnable, onDismiss }: { unsure: boolean; onEnable: () => void; onDismiss: () => void }) {
  return (
    <aside class="gpu-hint" aria-label="GPU reranker">
      <p class="gpu-hint-text">
        <b>{unsure ? "Not sure about this one? A second read may help." : "Want a sharper ranking?"}</b>
        Switch on the GPU reranker: a fine-tuned model re-reads the top 50 functions on my server. Cross-validated with whole projects held out of training, it put
        a function the fix changed in the top 10 for 4 to 10 more bugs in every 100, in all six languages. It sends your bug report and those 50
        functions to the server, which keeps only the scores, for a day. <a href={href("benchmarks")}>See the numbers</a>.
      </p>
      <div class="gpu-hint-actions">
        <button class="btn primary" type="button" onClick={onEnable}>Turn on the GPU reranker</button>
        <button class="link-btn" type="button" onClick={onDismiss}>Not now</button>
      </div>
    </aside>
  );
}

const BAND_TEXT = {
  high: "High confidence",
  medium: "Medium confidence",
  low: "Low confidence",
} as const;

function Confidence({ p, gpu, uncalibrated }: { p: number; gpu: boolean; uncalibrated?: boolean }) {
  const b = band(p);
  return (
    <p class={`confidence ${b}`} title="Cross-validated on 7,843 bugs, with whole projects held out of the estimate's training: when it says high, the fix was in the top 10 about 9 times in 10; medium, about 2 in 3; low, about 2 in 5. On SWE-bench Lite it ran about 10 points high and on SWE-bench Multilingual about 6, so read it as a rough guide.">
      <b>{uncalibrated ? "Rough estimate" : BAND_TEXT[b]}</b> · {Math.round(p * 100)}% chance a function the fix changes is in the top 10{gpu ? " (estimated before the GPU reranker, which usually does a little better)" : ""}.
      {uncalibrated && " Confidence calibration was measured on Python, JS/TS, Go, Java, and Rust — treat this score as a rough guide on other languages."}
      {b === "low" && " Allfather reads stack traces, error messages and function names as separate clues, so adding any you have gives it more to go on."}
    </p>
  );
}
