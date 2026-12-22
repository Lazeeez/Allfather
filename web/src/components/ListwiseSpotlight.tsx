import { useState } from "preact/hooks";
import { Bars } from "./Bars.tsx";
import { Seg } from "./Seg.tsx";
import { pct } from "../lib/format.ts";

type StageView = "comparison" | "why";

const LISTWISE_METRICS = [
  { label: "Stage-4 Listwise · Function Hit@1", value: 0.5811, detail: "+12.4 pts vs baseline · 66 wins / 20 losses (p < 0.0005)", emphasis: true },
  { label: "Stage-3 Baseline · Function Hit@1", value: 0.4568, detail: "offline localizer top-1 before cluster rerank" },
  { label: "Stage-4 Listwise · Function MRR", value: 0.6401, detail: "+8.8 pts · 82 wins / 32 losses (p = 0.0005)", emphasis: true },
  { label: "Stage-3 Baseline · Function MRR", value: 0.5519, detail: "mean reciprocal rank before listwise rerank" },
  { label: "Stage-4 Listwise · Function Hit@5", value: 0.7135, detail: "+3.0 pts · 17 wins / 6 losses (p = 0.035)", emphasis: true },
  { label: "Stage-3 Baseline · Function Hit@5", value: 0.6838, detail: "top-5 before listwise rerank" },
];

export function ListwiseSpotlight() {
  const [view, setView] = useState<StageView>("comparison");
  return (
    <section class="card frame block" style={{ marginTop: "1.75rem" }}>
      <div class="row-between" style={{ gap: "0.75rem", flexWrap: "wrap" }}>
        <div>
          <p class="kicker">Stage-4 Opt-In Reranker · PACE Verified Snapshot (n = 370 / 580)</p>
          <h2>Call-graph listwise reranking: +12.4 pts on Function Hit@1</h2>
        </div>
        <Seg
          small
          label="Stage-4 view"
          value={view}
          onChange={setView}
          options={[["comparison", "Before vs. After"], ["why", "How it works"]] as const}
        />
      </div>
      <p class="card-lede">
        Instead of scoring each candidate in isolation, Stage-4 reads the top-10 candidate functions together alongside their 1-hop
        callers and callees (tested with <code>Qwen/Qwen3-Coder-30B-A3B-Instruct</code> on 370 fresh-2026 bugs across six languages).
        Try it locally with Ollama or any OpenAI/Anthropic-compatible endpoint via <code>allfather locate "..." --listwise</code>.
      </p>
      {view === "comparison" ? (
        <>
          <Bars label="Stage-3 baseline vs. Stage-4 listwise reranking (n=370 fresh-2026)" format={pct} rows={LISTWISE_METRICS} />
          <p class="note">
            Paired bootstrap (2,000 resamples): Hit@1 95% CI <b>+7.8% to +17.3%</b> (p &lt; 0.0005), MRR 95% CI <b>+5.8% to +11.9%</b> (p = 0.0005).
            Archived in <code>results/research/listwise_7877945_n370_snapshot.json</code>.
          </p>
        </>
      ) : (
        <ol class="steps" style={{ marginTop: "0.75rem" }}>
          <li class="frame">
            <span class="numeral" aria-hidden="true">1</span>
            <b>Cluster the top 10.</b> Stage-3 hands over the top-10 candidate functions plus their resolved callers and callees from the static call graph.
          </li>
          <li class="frame">
            <span class="numeral" aria-hidden="true">2</span>
            <b>Compare them side by side.</b> Reading caller and callee together lets the model distinguish the symptom site (e.g., an HTTP handler) from the true root-cause helper ranked #4–#8.
          </li>
          <li class="frame">
            <span class="numeral" aria-hidden="true">3</span>
            <b>Promote the root cause to #1.</b> Outputs a reordered top-10 plus an adaptive shortlist count — raising Function Hit@1 from 45.7% to 58.1% (+12.4 pts) and All@5 from 34.3% to 38.9%.
          </li>
        </ol>
      )}
    </section>
  );
}
