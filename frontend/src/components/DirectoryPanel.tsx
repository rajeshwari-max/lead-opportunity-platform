import { useEffect, useState } from "react";
import { VERTICALS } from "@/lib/types";

export async function leadRequest(path: string, method = "GET", body?: unknown) {
  const response = await fetch(`/api${path}`, { method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body) });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Check the form and try again.");
  return data;
}

// Directories show Keywords, Websites and the Whitelist. The general
// Organisations tab was removed on request (2026-11-24); the Whitelist tab
// (2026-11-30) manages only whitelisted organisations (stored as kind
// "organisation", role "whitelist"). Leads from them are flagged
// (backend services/whitelist.py). Resource organisations stay stored and are
// still offered in the Add lead form.
type Kind = "keyword" | "website" | "whitelist";
export type DirectoryEntry = { id: number; kind: "keyword" | "website" | "organisation"; name: string; scope: string; url: string;
  institution: string; location: string; role: string; status: string; notes: string;
  review_date: string | null; review_due?: boolean; reviewed_at?: string | null;
  performance?: { runs: number; found: number; saved: number; last_attempt: string | null };
  standing?: SourceStanding | null };
// Where a website stands (backend services/source_standing.py).
type SourceStanding = { last_run: string | null; last_found: number | null; empty_streak: number;
  last_found_at: string | null; days_since_found: number | null; auto_review_since: string | null; suggest_drop: boolean };
function standingLine(s?: SourceStanding | null): string {
  if (!s || !s.last_run) return "Not run yet";
  const last = `Last run ${s.last_run.slice(0, 10)}: ${s.last_found ?? 0} found`;
  const streak = s.empty_streak > 0 ? ` · nothing found in the last ${s.empty_streak} run${s.empty_streak === 1 ? "" : "s"}` : "";
  const since = s.last_found_at ? ` · last result ${s.days_since_found === 0 ? "today" : `${s.days_since_found} day(s) ago`}` : " · no results recorded";
  return last + streak + since;
}
type History = { action: string; note: string; actor: string; created_at: string };
const blank = (): Omit<DirectoryEntry, "id" | "kind"> => ({ name: "", scope: "", url: "", institution: "", location: "", role: "", status: "active", notes: "", review_date: null });
const normalName = (value: string) => value.trim().replace(/\s+/g, " ").toLocaleLowerCase();
function normalUrl(value: string) {
  if (!value.trim()) return "";
  try {
    const parsed = new URL(value);
    const host = parsed.hostname.toLocaleLowerCase().replace(/^www\./, "");
    const path = parsed.pathname.replace(/\/+$/, "").toLocaleLowerCase();
    const query = [...parsed.searchParams.entries()].sort(([a], [b]) => a.localeCompare(b));
    return `${host}${path}${query.length ? `?${new URLSearchParams(query).toString()}` : ""}`;
  } catch { return value.trim().toLocaleLowerCase().replace(/\/+$/, ""); }
}

export function DirectoryPanel({ isAdmin, readOnly, initiallyOpen = false }: { isAdmin: boolean; readOnly: boolean; initiallyOpen?: boolean }) {
  const [kind, setKind] = useState<Kind>("keyword"), [rows, setRows] = useState<DirectoryEntry[]>([]);
  const [open, setOpen] = useState(initiallyOpen), [query, setQuery] = useState("");
  const [edit, setEdit] = useState<ReturnType<typeof blank>>(blank), [id, setId] = useState<number | null>(null);
  const [error, setError] = useState(""), [notice, setNotice] = useState(""), [busy, setBusy] = useState(false);
  const [events, setEvents] = useState<History[]>([]), [action, setAction] = useState("reviewed"), [note, setNote] = useState("");
  const writable = isAdmin && !readOnly;
  const apiKind = kind === "whitelist" ? "organisation" : kind;
  const keep = (data: DirectoryEntry[]) => kind === "whitelist" ? data.filter(r => r.role === "whitelist") : data;
  async function load() { setRows(keep(await leadRequest(`/directories/${apiKind}`))); }
  async function run(fn: () => Promise<void>) {
    setBusy(true); setError(""); setNotice("");
    try { await fn(); } catch (e) { setError(e instanceof Error ? e.message : "Request failed"); } finally { setBusy(false); }
  }
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setBusy(true); setError(""); setRows([]);
    leadRequest(`/directories/${apiKind}`).then(data => { if (!cancelled) setRows(keep(data)); })
      .catch(e => { if (!cancelled) setError(e.message); }).finally(() => { if (!cancelled) setBusy(false); });
    return () => { cancelled = true; };
  }, [open, kind]);
  function switchKind(value: Kind) { setKind(value); setEdit(blank()); setId(null); setEvents([]); setNote(""); setQuery(""); }
  async function selectEntry(row: DirectoryEntry) {
    setId(row.id); const { name, scope, url, institution, location, role, status, notes, review_date } = row;
    setEdit({ name, scope, url, institution, location, role, status, notes, review_date }); setNote(""); setEvents([]);
    setEvents(await leadRequest(`/directories/${apiKind}/${row.id}/events`));
  }
  const filtered = rows.filter(r => `${r.name} ${r.scope} ${r.url} ${r.institution}`.toLowerCase().includes(query.toLowerCase()));
  const current = rows.find(row => row.id === id);
  const nameChanged = !current || normalName(current.name) !== normalName(edit.name);
  const urlChanged = !current || normalUrl(current.url) !== normalUrl(edit.url);
  const duplicate = rows.find(row => row.id !== id && (
    (nameChanged && normalName(row.name) === normalName(edit.name)) ||
    (kind === "website" && urlChanged && !!normalUrl(edit.url) && normalUrl(row.url) === normalUrl(edit.url))
  ));
  const singular = kind === "keyword" ? "keyword" : kind === "website" ? "source website" : "whitelisted organisation";
  return <section className="dl-panel" id="directories">
    <button className="dl-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>Directories <span>Keywords, source websites and whitelisted organisations</span></button>
    {open && <div className="p-4 space-y-4">
      <div className="flex flex-wrap gap-3">{(["keyword", "website", "whitelist"] as Kind[]).map(k => <button type="button" className="ud-control" aria-pressed={kind === k} disabled={busy} key={k} onClick={() => switchKind(k)}>{k === "keyword" ? "Keywords" : k === "website" ? "Websites" : "Whitelist"}</button>)}</div>
      {kind === "keyword" && <p>Active terms feed the keyword classifier. Core classification rules also apply. Reviewed labels stay protected; changes do not retrain the ML model.</p>}
      {kind === "whitelist" && <p>Leads whose organisation or source names a whitelisted organisation are flagged “Whitelisted” in the list and in the opportunity brief. Add other names it goes by (for example “UNDP, United Nations Development Programme”) so every spelling is caught.</p>}
      {kind === "website" && <p>Track source performance and follow-ups. Paused or dropped websites are excluded from new scrape runs. Candidate websites need a scraper before they can run.</p>}
      <p>{rows.length} saved {kind === "website" ? "websites" : kind === "keyword" ? "keywords" : "whitelisted organisations"}{rows.filter(r => r.review_due).length ? ` · ${rows.filter(r => r.review_due).length} reviews due` : ""}</p>
      {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
      <label className="block">Search directory<input className="ud-input" value={query} onChange={e => setQuery(e.target.value)} /></label>
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="max-h-[480px] overflow-y-auto space-y-2">{!busy && !filtered.length && <p>No matching entries.</p>}{filtered.map(row => <button type="button" disabled={busy} className="dl-lead w-full text-left" key={row.id} onClick={() => void run(() => selectEntry(row))}><strong>{row.name}</strong><span>{row.status} · {row.scope || row.role || "Candidate"}{row.review_due ? " · Review due" : ""}</span>
          {kind === "website" && <small>{row.performance?.runs || 0} runs · {row.performance?.found || 0} found · {row.performance?.saved || 0} saved · Last attempt: {row.performance?.last_attempt?.slice(0, 10) || "None recorded"}</small>}
          {kind === "website" && row.scope && <small className="dl-standing">{standingLine(row.standing)}</small>}
          {kind === "website" && row.standing?.suggest_drop && <small className="dl-suggest-drop">Suggested: drop · in review since {row.standing.auto_review_since?.slice(0, 10)} with nothing found</small>}
          {kind === "website" && !row.standing?.suggest_drop && row.standing?.auto_review_since && <small className="dl-auto-review">Moved to review automatically on {row.standing.auto_review_since.slice(0, 10)}</small>}</button>)}</div>
        <div>
          {writable && <button type="button" className="ud-primary-button" disabled={busy} onClick={() => { setId(null); setEdit(blank()); setEvents([]); setNote(""); setError(""); setNotice(""); }}>+ Add {singular}</button>}
          {(writable || id !== null) && <form className="space-y-3 dl-entry-form" onSubmit={e => { e.preventDefault(); if (duplicate) return; void run(async () => {
            const saved = await leadRequest(`/directories/${apiKind}${id ? `/${id}` : ""}`, id ? "PUT" : "POST", kind === "whitelist" ? { ...edit, role: "whitelist" } : edit);
            setId(saved.id); await load(); setEvents(await leadRequest(`/directories/${apiKind}/${saved.id}/events`)); setNotice(`${singular[0].toUpperCase() + singular.slice(1)} saved successfully`);
          }); }}><fieldset disabled={busy || !writable} className="space-y-3">
            <h3>{id === null ? `Add a ${singular}` : `Edit ${singular}`}</h3>
            {kind === "website" && current?.standing?.suggest_drop && current.status !== "dropped" && writable && <div role="note" className="dl-duplicate"><strong>Suggested: drop.</strong> Nothing has been found since this website moved to review on {current.standing.auto_review_since?.slice(0, 10)}. <button type="button" onClick={() => setEdit({ ...edit, status: "dropped", notes: edit.notes || `Dropped: nothing found in the last ${current.standing?.empty_streak} runs; in review since ${current.standing?.auto_review_since?.slice(0, 10)}.` })}>Drop this website</button> then press Save changes. Dropped websites are no longer scraped.</div>}
            <p className="ud-sub">{kind === "keyword" ? "Enter the search term and choose where it belongs." : kind === "website" ? "Enter the source name and its website address." : "Enter the organisation’s name and any other names it is listed under."}</p>
            <label className="block">{kind === "keyword" ? "Keyword" : kind === "website" ? "Source name" : "Organisation name"}<input className="ud-input" required maxLength={256} value={edit.name} onChange={e => setEdit({ ...edit, name: e.target.value })} placeholder={kind === "keyword" ? "e.g. climate resilience" : kind === "website" ? "e.g. Example Foundation grants" : "e.g. UNICEF"} /></label>
            {kind === "whitelist" && <label className="block">Other names (optional, comma-separated)<input className="ud-input" maxLength={256} value={edit.institution} onChange={e => setEdit({ ...edit, institution: e.target.value })} placeholder="e.g. United Nations Children's Fund" /></label>}
            {kind === "keyword" && <label className="block">Vertical<select className="ud-input" required value={edit.scope} onChange={e => setEdit({ ...edit, scope: e.target.value })}><option value="">Choose a vertical</option>{VERTICALS.map(v => <option key={v}>{v}</option>)}</select></label>}
            {kind === "website" && <label className="block">Website URL<input className="ud-input" required type="url" maxLength={2048} value={edit.url} onChange={e => setEdit({ ...edit, url: e.target.value })} placeholder="https://example.org/opportunities" /></label>}
            {duplicate && <div role="alert" className="dl-duplicate"><strong>Already added:</strong> {duplicate.name}{duplicate.scope ? ` · ${duplicate.scope}` : duplicate.role ? ` · ${duplicate.role}` : ""}. <button type="button" onClick={() => void run(() => selectEntry(duplicate))}>Open existing entry</button></div>}
            <details className="dl-advanced">
              <summary>Optional details</summary>
              {kind === "website" && <label className="block">Installed scraper key<input className="ud-input" value={edit.scope} onChange={e => setEdit({ ...edit, scope: e.target.value })} placeholder="Leave blank for a new candidate source" /><small>Only use this when a technical scraper has already been installed.</small></label>}
              <label className="block">Status<select className="ud-input" value={edit.status} onChange={e => setEdit({ ...edit, status: e.target.value })}>{["active", "review", "paused", "dropped"].map(s => <option key={s}>{s}</option>)}</select></label>
              <label className="block">Next review date<input className="ud-input" type="date" value={edit.review_date || ""} onChange={e => setEdit({ ...edit, review_date: e.target.value || null })} /></label>
              <label className="block">Notes<textarea className="ud-input" required={edit.status === "dropped"} maxLength={10000} value={edit.notes} onChange={e => setEdit({ ...edit, notes: e.target.value })} /></label>
            </details>
            {writable && <button className="ud-primary-button" type="submit" disabled={!!duplicate}>{id === null ? `Add ${singular}` : "Save changes"}</button>}
          </fieldset></form>}
          {id !== null && <>
            {writable && <form className="mt-4 space-y-3" onSubmit={e => { e.preventDefault(); void run(async () => {
              await leadRequest(`/directories/${apiKind}/${id}/events`, "POST", { action, note, review_date: edit.review_date });
              setNote(""); setEvents(await leadRequest(`/directories/${apiKind}/${id}/events`)); await load(); setNotice("Follow-up recorded");
            }); }}><fieldset disabled={busy}><legend>Record follow-up</legend><label className="block">Action<select className="ud-input" value={action} onChange={e => setAction(e.target.value)}>{["pinged", "reviewed", "no_response", "response_received"].map(s => <option value={s} key={s}>{s.replace(/_/g, " ")}</option>)}</select></label><label className="block">Follow-up note<textarea className="ud-input" required maxLength={10000} value={note} onChange={e => setNote(e.target.value)} /></label><button type="submit" className="ud-control">Record follow-up</button></fieldset></form>}
            <h3 className="mt-4 font-semibold">History</h3><ul>{events.map((ev, i) => <li key={i} className="py-2 border-b">{ev.created_at.slice(0, 10)} · {ev.action} · {ev.actor}<p>{ev.note}</p></li>)}</ul>
          </>}
        </div>
      </div>
    </div>}
  </section>;
}
