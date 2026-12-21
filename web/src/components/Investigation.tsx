import { forwardRef } from "preact/compat";
import { useImperativeHandle, useRef, useState } from "preact/hooks";
import type { RankStage, RepoInfo, WireHit } from "../worker/protocol.ts";
import { addCandidate, candidateUrl, createInvestigation, investigationKey, MAX_INVESTIGATION_BYTES, parseInvestigation, persistInvestigation, pinnedReference, readInvestigation, sameSnapshot,
  type Candidate, type EvidenceStatus, type Investigation as Notebook } from "../lib/investigation.ts";

export interface InvestigationHandle { add(hit: WireHit, rank: number, stage: RankStage, issue: string): void }
const tabNotes = new Map<string, { doc: Notebook; remember: boolean }>();
// Source text stays strictly in tab memory — never written to localStorage or exported JSON.
const tabSources = new Map<string, string>();

type ProbeMode = "regex" | "call" | "guard";
interface ProbeOutput {
  checkLabel: string;
  outcomeText: string;
  matches: number;
  error?: string;
}

const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const GUARD_RE = /\b(?:if|elif|else\s+if|switch|match|case|guard|assert|raise|throw|return|try|catch|except)\b/;

function runClientProbe(source: string, startLine: number, mode: ProbeMode, pattern: string): ProbeOutput {
  const lines = source.split("\n");
  const pat = pattern.trim();
  let re: RegExp;
  let checkLabel: string;
  if (mode === "regex") {
    if (!pat) return { checkLabel: "regex", outcomeText: "", matches: 0, error: "Enter a regex pattern to search this candidate." };
    try {
      re = new RegExp(pat, "i");
    } catch (err) {
      return { checkLabel: `regex /${pat}/`, outcomeText: "", matches: 0, error: `Invalid regex: ${(err as Error).message}` };
    }
    checkLabel = `Client regex probe /${pat}/`;
  } else if (mode === "call") {
    if (!pat) return { checkLabel: "call", outcomeText: "", matches: 0, error: "Enter a function or method name to find call sites." };
    re = new RegExp(`\\b${escapeRe(pat)}\\s*\\(`);
    checkLabel = `Client call-site probe for ${pat}()`;
  } else {
    re = GUARD_RE;
    checkLabel = pat ? `Client branch-guard probe matching "${pat}"` : "Client branch-guard probe";
  }
  const hits: string[] = [];
  lines.forEach((ln, idx) => {
    if (!re.test(ln)) return;
    if (mode === "guard" && pat && !ln.toLowerCase().includes(pat.toLowerCase())) return;
    hits.push(`L${startLine + idx}: ${ln.trim().slice(0, 120)}`);
  });
  const outcomeText = hits.length
    ? `${hits.length} match${hits.length === 1 ? "" : "es"}:\n${hits.slice(0, 6).join("\n")}${hits.length > 6 ? `\n…(+${hits.length - 6} more)` : ""}`
    : "0 matches in this candidate.";
  return { checkLabel, outcomeText, matches: hits.length };
}

function CandidateProbe({ source, startLine, onApply }: {
  source: string;
  startLine: number;
  onApply: (check: string, outcome: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<ProbeMode>("regex");
  const [pattern, setPattern] = useState("");
  const [result, setResult] = useState<ProbeOutput | null>(null);
  if (!open) {
    return <button class="link-btn" type="button" onClick={() => setOpen(true)}>Quick probe</button>;
  }
  const execute = () => setResult(runClientProbe(source, startLine, mode, pattern));
  return (
    <div class="probe-box" role="region" aria-label="Client diagnostic probe">
      <div class="input-row">
        <select aria-label="Probe type" value={mode} onChange={(e) => setMode(e.currentTarget.value as ProbeMode)}>
          <option value="regex">Regex match</option>
          <option value="call">Call site</option>
          <option value="guard">Branch guards</option>
        </select>
        <input
          type="text"
          value={pattern}
          onInput={(e) => setPattern(e.currentTarget.value)}
          onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); execute(); } }}
          placeholder={mode === "call" ? "callee name (e.g. validate)" : mode === "guard" ? "optional filter term" : "regex pattern (e.g. timeout|null)"}
        />
        <button class="btn" type="button" onClick={execute}>Run</button>
        <button class="link-btn" type="button" onClick={() => setOpen(false)}>Close</button>
      </div>
      {result && (
        <div class="note">
          {result.error ? (
            <span class="error">{result.error}</span>
          ) : (
            <>
              <pre class="src" style={{ whiteSpace: "pre-wrap", margin: "0.35rem 0" }}>{result.outcomeText}</pre>
              <button class="link-btn" type="button" onClick={() => onApply(result.checkLabel, result.outcomeText)}>
                Record as check &amp; outcome
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}

export const Investigation = forwardRef<InvestigationHandle, { info: RepoInfo; sourceOf?: (id: string) => string | undefined }>(({ info, sourceOf }, ref) => {
  const key = investigationKey(info);
  const [initial] = useState(() => {
    const cached = tabNotes.get(key);
    if (cached) return { ...cached, error: null };
    const saved = readInvestigation(info);
    return { ...saved, remember: !!saved.doc };
  });
  const [doc, setDoc] = useState<Notebook | null>(initial.doc);
  const current = useRef(doc);
  const [remember, setRemember] = useState(initial.remember);
  const [notice, setNotice] = useState(initial.error ?? "");
  const [open, setOpen] = useState(!!initial.doc);
  const [confirmClear, setConfirmClear] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  function update(next: Notebook) {
    current.current = next;
    tabNotes.set(key, { doc: next, remember });
    setDoc(next);
    if (remember && !persistInvestigation(info, next)) setNotice("Could not save on this device. Your notes remain in this tab; export a copy.");
  }
  useImperativeHandle(ref, () => ({ add(hit, rank, stage, issue) {
    try {
      tabSources.set(hit.id, hit.text);
      const previous = current.current ?? createInvestigation(info, issue);
      const next = addCandidate(previous, hit, rank, stage);
      setNotice(next === previous ? "This candidate is already in your investigation." : "Candidate added. Record a check and what you observe.");
      update(next);
      setOpen(true);
    } catch (error) { setNotice((error as Error).message); }
  } }));
  function changeCandidate(id: string, patch: Partial<Candidate>) {
    if (current.current) update({ ...current.current, candidates: current.current.candidates.map(c => c.id === id ? { ...c, ...patch } : c) });
  }
  function download() {
    if (!doc) return;
    const blob = new Blob([JSON.stringify(doc, null, 2) + "\n"], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url; link.download = "allfather-investigation.json"; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  async function importFile(selected: File | undefined) {
    if (!selected) return;
    try {
      if (selected.size > MAX_INVESTIGATION_BYTES) throw new Error("Investigation file is too large.");
      const next = parseInvestigation(await selected.text());
      if (!sameSnapshot(next, info)) throw new Error("Load the same repository snapshot and folder before importing these notes.");
      if (current.current?.candidates.length || current.current?.issue) throw new Error("Export and clear the current investigation before importing another.");
      update(next); setOpen(true); setNotice("Investigation imported into this tab.");
    } catch (error) { setNotice((error as Error).message); }
    if (file.current) file.current.value = "";
  }
  return <section class="investigation" aria-label="Investigation">
    <div class="investigation-head">
      <button type="button" class="link-btn" aria-expanded={open} onClick={() => setOpen(!open)}>Investigation{doc ? ` (${doc.candidates.length})` : ""}</button>
      <span class="small muted">Checks and notes stay on your device</span>
    </div>
    {notice && <p class="note" role="status">{notice}</p>}
    {open && <>
      <p class="note">Save candidates from the results, run a quick client-side probe or manual check, and record what you observe. Evidence labels are your assessment, not a verified diagnosis.</p>
      {doc && <>
        <p class="note">{pinnedReference(doc.reference) ? "Commit" : "Content snapshot"}: <code>{doc.snapshot}</code>{!pinnedReference(doc.reference) && " · GitHub links use the loaded reference and may change."}</p>
        <label class="investigation-field">Issue being investigated<textarea value={doc.issue} maxLength={10000} onInput={e => update({ ...doc, issue: e.currentTarget.value })} /></label>
        <ol class="investigation-candidates">{doc.candidates.map(c => {
          const src = tabSources.get(c.id) ?? sourceOf?.(c.id);
          return <li key={c.id}>
            {info.via === "local folder"
              ? <span>{c.path}:{c.line} · {c.qualname}</span>
              : <a href={candidateUrl(doc, c)} target="_blank" rel="noopener noreferrer">{c.path}:{c.line} · {c.qualname}</a>}
            <p class="note">Saved at rank {c.rank} · {c.stage} search</p>
            {src && <CandidateProbe source={src} startLine={c.line} onApply={(check, outcome) => changeCandidate(c.id, { check, outcome })} />}
            <label class="investigation-field">Check to perform<textarea value={c.check} maxLength={2000} placeholder="For example: compare a failing input with a working input." onInput={e => changeCandidate(c.id, { check: e.currentTarget.value })} /></label>
            <label class="investigation-field">Observed outcome<textarea value={c.outcome} maxLength={4000} onInput={e => changeCandidate(c.id, { outcome: e.currentTarget.value })} /></label>
            <label>Evidence for this candidate <select value={c.status} onChange={e => changeCandidate(c.id, { status: e.currentTarget.value as EvidenceStatus })}>
              <option value="unreviewed">Not checked</option><option value="supports">Supports</option><option value="contradicts">Contradicts</option><option value="inconclusive">Inconclusive</option>
            </select></label>
            <button class="link-btn" type="button" onClick={() => update({ ...doc, candidates: doc.candidates.filter(item => item.id !== c.id) })}>Remove candidate</button>
          </li>;
        })}</ol>
        <label class="investigation-remember"><input type="checkbox" checked={remember} onChange={e => {
          const enabled = e.currentTarget.checked;
          if (persistInvestigation(info, enabled ? doc : null)) { tabNotes.set(key, { doc, remember: enabled }); setRemember(enabled); setNotice(enabled ? "Saved on this device." : "Saved copy removed. Notes remain in this tab."); }
          else setNotice("Device storage is unavailable. Export a copy of your notes.");
        }} /> Remember this investigation on this device</label>
      </>}
      <div class="investigation-actions">
        <button class="btn" type="button" disabled={!doc} onClick={download}>Export investigation</button>
        <button class="btn" type="button" onClick={() => file.current?.click()}>Import investigation</button>
        {doc && <button class="link-btn" type="button" onClick={() => setConfirmClear(!confirmClear)}>Clear investigation</button>}
        <input ref={file} type="file" accept="application/json,.json" hidden onChange={e => void importFile(e.currentTarget.files?.[0])} />
      </div>
      {confirmClear && <p class="note">Remove these notes from this tab and this device? Export first to keep a copy. <button class="link-btn" type="button" onClick={() => {
        if (remember && !persistInvestigation(info, null)) { setNotice("Could not remove the saved copy from device storage."); return; }
        tabNotes.delete(key); current.current = null; setDoc(null); setRemember(false); setConfirmClear(false); setNotice("Investigation cleared.");
      }}>Remove notes</button> <button class="link-btn" type="button" onClick={() => setConfirmClear(false)}>Cancel</button></p>}
    </>}
  </section>;
});
