import { useEffect, useRef, useState } from "preact/hooks";
import { Bookmarklet } from "../components/Bookmarklet.tsx";
import { Icon, type IconName } from "../components/Icons.tsx";
import { InstallTabs } from "../components/InstallTabs.tsx";
import { RING_SIZE, RuneRing, runeAngle } from "../components/RuneRing.tsx";
import { Tile } from "../components/Tile.tsx";
import { bestBrowserStage, type Lite, type Summary, stagesAt } from "../lib/data.ts";
import showcase from "../assets/showcase.json";
import { reducedMotion } from "../lib/motion.ts";
import { load, save } from "../lib/storage.ts";
import { href, navigate, searchHref } from "../lib/router.ts";
import { issueNumber } from "../engine/github.ts";
import { fetchUsage, type Usage } from "../lib/feedback.ts";
import { LiveLine, useLive } from "../components/Live.tsx";

const EXAMPLES = ["pallets/flask", "axios/axios", "gin-gonic/gin", "BurntSushi/ripgrep"];
const DEMO_REPO = "pallets/flask";
const DEMO_QUERY = "url_for fails to build a URL for a blueprint endpoint";
const warmed = new Set<string>();
function warmRepo(repo: string) {
  const proxy = import.meta.env.VITE_ARCHIVE_PROXY as string | undefined;
  const conn = (navigator as Navigator & { connection?: { saveData?: boolean } }).connection;
  if (!proxy || conn?.saveData || warmed.has(repo)) return;
  warmed.add(repo);
  void fetch(`${proxy.replace(/\/+$/, "")}/${repo}/HEAD`, { mode: "cors", credentials: "omit" }).catch(() => {});
}
const SHOW_USAGE_FROM = 100;
const SHOW_RATING_FROM = 30;

function UsageLine() {
  const [usage, setUsage] = useState<Usage | null>(null);
  useEffect(() => {
    void fetchUsage().then(setUsage);
  }, []);
  if (!usage || usage.searches < SHOW_USAGE_FROM) return null;
  const rated = usage.up + usage.down;
  const since = usage.since ? new Date(`${usage.since}T00:00:00Z`).toLocaleDateString(undefined, { month: "long", year: "numeric", timeZone: "UTC" }) : null;
  return (
    <p class="quickstart-usage">
      {usage.searches.toLocaleString()} searches on {usage.repos.toLocaleString()} repositories{since && ` since ${since}`}
      {rated >= SHOW_RATING_FROM && ` · ${Math.round((100 * usage.up) / rated)}% of ${rated.toLocaleString()} rated results marked as the right place`}
    </p>
  );
}

function QuickStart({ onType, onAim }: { onType: () => void; onAim: (target: HTMLElement | null) => void }) {
  const [repo, setRepo] = useState("");
  const live = useLive();
  const go = (name: string) => {
    navigate(href("search", null, { repo: name.trim(), issue: issueNumber(name) ?? undefined }));
  };
  return (
    <form class="quickstart" onSubmit={(e) => { e.preventDefault(); if (repo.trim()) go(repo); }}>
      <div class="quickstart-box">
        <span class="quickstart-prefix" aria-hidden="true">github.com/</span>
        <input type="text" value={repo} onInput={(e) => { setRepo(e.currentTarget.value); onType(); }} placeholder="owner/repository" aria-label="GitHub repository"
          autoComplete="off" spellcheck={false} />
        <button class="btn primary" type="submit" onMouseEnter={(e) => onAim(e.currentTarget)} onMouseLeave={() => onAim(null)}
          onFocus={(e) => onAim(e.currentTarget)} onBlur={() => onAim(null)}>Search it</button>
      </div>
      <p class="quickstart-examples">
        or try{" "}
        <a
          class="demo-pill"
          href={searchHref({ repo: DEMO_REPO }, DEMO_QUERY)}
          onMouseEnter={() => warmRepo(DEMO_REPO)}
          onFocus={() => warmRepo(DEMO_REPO)}
        >
          live bug demo ({DEMO_REPO}) →
        </a>
        {" · "}
        {EXAMPLES.map((name, i) => (
          <span key={name}>
            {i > 0 && (i === EXAMPLES.length - 1 ? " or " : ", ")}
            <a href={href("search", null, { repo: name })} onMouseEnter={() => warmRepo(name)} onFocus={() => warmRepo(name)}>{name}</a>
          </span>
        ))}
        {" · "}
        <a href={href("search")}>open a local folder or daemon</a>
        {" · "}
        <a href="#install-anywhere">CLI &amp; MCP</a>
      </p>
      <LiveLine live={live} />
      <UsageLine />
    </form>
  );
}

type Example = { id: string; repo: string; title: string; code: string; top: [name: string, path: string, fixed: boolean][] };
const EXAMPLES_RUN = showcase as Example[];

/**
 * What a search looks like: a real SWE-bench Lite bug, a different one on every visit
 * (scripts/export_showcase.py picks them), with the full pipeline's actual top results from the
 * evaluation run and the functions the maintainers' fix changed marked.
 */
function Preview() {
  // Each visit starts on the next example so visitors never see the same bug twice in a row,
  // and can also cycle interactively through real SWE-bench Lite examples.
  const [idx, setIdx] = useState(() => {
    const n = EXAMPLES_RUN.length;
    const last = load<number>("showcase", -1);
    const next = last >= 0 && last < n ? (last + 1) % n : Math.floor(Math.random() * n);
    save("showcase", next);
    return next;
  });
  const ex = EXAMPLES_RUN[idx];
  const cycle = () => {
    const next = (idx + 1) % EXAMPLES_RUN.length;
    save("showcase", next);
    setIdx(next);
  };
  return (
    <div class="preview" aria-label={`Example: searching ${ex.repo} for a real bug report`} role="region">
      <div class="preview-bar">
        <i /><i /><i /><span>{ex.repo} · SWE-bench Lite</span>
        <span class="preview-actions">
          <span class="preview-state">ranked #1</span>
          <button type="button" class="link-btn preview-next" onClick={cycle} title="Show another real bug example">
            Next example ↻
          </button>
          <a class="link-btn preview-try" href={href("search", null, { repo: ex.repo })}>
            Search {ex.repo} →
          </a>
        </span>
      </div>
      <div class="preview-body" key={ex.id}>
        <div class="preview-issue">
          <span class="preview-label">Bug report</span>
          <p>{ex.title}</p>
          <code>{ex.code}</code>
        </div>
        <ol class="preview-results">
          {ex.top.map(([name, path, fixed], i) => (
            <li key={`${path}::${name}`} class={fixed ? "fixed" : ""}>
              <span class="rank">{i + 1}</span>
              <span class="qual">{name}</span>
              <span class="path">{path}</span>
              {fixed && <span class="reason">changed by the real fix</span>}
            </li>
          ))}
        </ol>
      </div>
    </div>
  );
}

const FEATURES: [IconName, string, string][] = [
  ["repo", "Any repository, any language", "Tree-sitter (WebAssembly) for Python, JavaScript, TypeScript, Go, Java and Rust plus a zero-dependency structural parser for 45+ more languages (C/C++, C#, Kotlin, Swift, Ruby, PHP, Solidity, and more). Open public repos, private GitHub repos with your own token, or local folders directly from disk."],
  ["report", "Reads bug reports like a developer", "Stack-trace frames (Python, JS/TS, Go, Java, Rust, C/C++ GDB, C#, Ruby and PHP), backticked identifiers, module and file paths and error strings are extracted as separate signals, scored with BM25 over the issue, its title and its quoted code, then weighed by a LambdaMART ranker."],
  ["vector", "Matches meaning, not just words", "In the background a 16.8 MB int8 static code-embedding model (Model2Vec potion-code-16M) embeds every function without a neural network; cosine similarity to the issue feeds a second ranker."],
  ["lock", "Private by design", `Parsing, indexing, embedding and ranking run in Web Workers. Local folders and private-token repositories never touch Allfather servers, ${import.meta.env.VITE_RERANK_SERVER ? "and for public repos your bug report leaves the tab only if you switch on the GPU reranker, which scores it against the top 50 functions" : "and your bug report never leaves the tab"}; I record only public search counts and your 👍/👎 votes.`],
];

const STEPS: [string, string, string][] = [
  ["1", "Point it at a repository.", "owner/name or any GitHub URL, including a branch or a subdirectory. The tree resolves to a commit and the parsed index is cached by its hash."],
  ["2", "Describe the bug.", "The text is tokenized code-aware: snake_case and camelCase names are split into words and also kept whole; stack traces and quoted names become their own features."],
  ["3", "Open the right function.", "Functions are ranked by gradient-boosted trees over lexical, mention and embedding features, each with the matched terms highlighted and a link to the exact line."],
];

export function Home({ summary, lite }: { summary: Summary | null; lite: Lite | null }) {
  const root = useRef<HTMLDivElement>(null);
  const [spin, setSpin] = useState(0);
  const [typing, setTyping] = useState(false);
  const [near, setNear] = useState<Set<number> | undefined>(undefined);
  const typingTimer = useRef(0);
  const onType = () => {
    if (reducedMotion()) return;
    setSpin((s) => s + 6);
    setTyping(true);
    clearTimeout(typingTimer.current);
    typingTimer.current = window.setTimeout(() => setTyping(false), 900);
  };
  const onAim = (target: HTMLElement | null) => {
    const ring = root.current?.querySelector<HTMLElement>(".rune-ring");
    const outer = ring?.querySelector<SVGElement>(".ring-outer");
    if (!target || !ring || !outer || getComputedStyle(ring).display === "none") return setNear(undefined);
    const t = getComputedStyle(outer).transform;
    const m = t && t !== "none" ? new DOMMatrix(t) : new DOMMatrix();
    const turn = (Math.atan2(m.b, m.a) * 180) / Math.PI + spin;
    const r = ring.getBoundingClientRect();
    const b = target.getBoundingClientRect();
    const want = (Math.atan2(b.top + b.height / 2 - (r.top + r.height / 2), b.left + b.width / 2 - (r.left + r.width / 2)) * 180) / Math.PI;
    const picked = new Set<number>();
    for (let i = 0; i < RING_SIZE; i++) {
      const d = ((((runeAngle(i) + turn - want) % 360) + 540) % 360) - 180;
      if (Math.abs(d) < 26) picked.add(i);
    }
    setNear(picked);
  };
  const fn = summary ? stagesAt(summary, "function").at(-1)! : null;
  const fl = summary ? stagesAt(summary, "file").at(-1)! : null;
  const browser = lite ? bestBrowserStage(lite.held_out.unseen)["hit@10"] : null;
  const multi = lite?.held_out.multilingual;
  return (
    <div ref={root}>
      <section class="hero">
        <RuneRing spin={spin} near={near} busy={typing} />
        <div class="container hero-text">
          <p class="badge">Free · Runs in your browser · Universal language support</p>
          <h1>Find the code behind any bug report.</h1>
          <p class="lede">
            Paste an issue, a stack trace or a one-line description. Allfather parses the repository into functions and ranks every one with BM25,
            learned rankers and code embeddings, showing the evidence behind each result.
          </p>
          <QuickStart onType={onType} onAim={onAim} />
        </div>
        <div class="container wide"><Preview /></div>
      </section>

      <section class="section">
        <div class="container">
          <div>
            <p class="kicker">Why Allfather</p>
            <h2>Bug triage without the grep.</h2>
            <p class="section-lede">A ranking cascade over every function in the repository: lexical retrieval, learned ranking and semantic similarity, computed on your device.</p>
          </div>
          <div class="features">
            {FEATURES.map(([icon, title, text], i) => (
              <div class="feature frame bracket" key={title} style={{ "--d": `${i * 0.06}s` }}>
                <Icon name={icon} />
                <h3>{title}</h3>
                <p>{text}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      <section class="section alt">
        <div class="container">
          <div>
            <p class="kicker">How it works</p>
            <h2>Three steps, a few seconds.</h2>
          </div>
          <ol class="steps">
            {STEPS.map(([n, title, text], i) => (
              <li key={n} class="frame" style={{ "--d": `${i * 0.06}s` }}>
                <span class="numeral" aria-hidden="true">{n}</span><b>{title}</b> {text}
              </li>
            ))}
          </ol>
          <a class="text-link" href={href("how")}>See what happens under the hood <span class="arrow" aria-hidden="true">→</span></a>
        </div>
      </section>

      <section class="section" id="install-anywhere">
        <div class="container">
          <div>
            <p class="kicker">Use Allfather everywhere</p>
            <h2>Browser, terminal, IDE, or coding agent.</h2>
            <p class="section-lede">
              Try public repos right here with zero install, or run the exact same calibrated ranking engine locally via <code>uvx</code>,
              the 10-tool MCP server, a sub-25 ms multi-repo daemon, VS Code, Cursor, or Neovim.
            </p>
          </div>
          <InstallTabs />
          <div style={{ marginTop: "1.25rem" }}><Bookmarklet /></div>
        </div>
      </section>

      <section class="section alt">
        <div class="container">
          <div>
            <p class="kicker">Measured, not claimed</p>
            <h2>Scored against the fixes maintainers actually made.</h2>
            <p class="section-lede">
              SWE-bench Lite: 300 real GitHub issues from 12 Python projects including Django, scikit-learn, SymPy and pytest, each searched
              in the code snapshot the benchmark supplies. The browser ranker is also tested on 30 projects excluded from its training,
              and on 498 bugs in JavaScript, TypeScript, Go, Java and Rust from two more public test sets.
            </p>
          </div>
          <div class="tiles four">
            <Tile label="Function to fix in the top 10" value={fn ? fn["hit@10"] : null} note={fn ? `full pipeline, ${fn.n} issues` : "full pipeline"} />
            <Tile label="File to fix in the top 5" value={fl ? fl["hit@5"] : null} note={fl ? `full pipeline, ${fl.n} issues` : "full pipeline"} />
            <Tile label="Function to fix in the top 10" value={browser} note={lite ? `in your browser, ${lite.held_out.unseen.keyword.n} bugs from 30 projects held out of training` : "in your browser"} />
            <Tile label="Function to fix in the top 10" value={multi ? bestBrowserStage(multi)["hit@10"] : null}
              note={multi ? `in your browser, ${multi.keyword.n} bugs in Go, Java, JavaScript, Rust and TypeScript` : "in your browser, five more languages"} />
          </div>
          <a class="text-link" href={href("benchmarks")}>See the full benchmarks <span class="arrow" aria-hidden="true">→</span></a>
        </div>
      </section>

      <section class="section cta-band">
        <div class="container narrow center">
          <h2>Find the fix in your own repository.</h2>
          <p class="section-lede">Free, and nothing to install.</p>
          <a class="btn primary large" href={href("search")}>Start searching</a>
        </div>
      </section>
    </div>
  );
}
