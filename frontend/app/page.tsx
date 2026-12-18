"use client";

import { FormEvent, useEffect, useMemo, useState } from "react";

type Filters = {
  parameters: string[];
  region?: Record<string, string | number | null> | null;
  date_range?: { start: string; end: string } | null;
  pressure_range?: { min: number; max: number; unit: string } | null;
  float_id?: string | null;
  ocean?: string | null;
  country?: string | null;
  max_records: number;
  clarification?: string | null;
  unsupported: string[];
};

type QueryResult = {
  prompt: string;
  filters: Filters;
  data_source: string;
  retrieved_at: string;
  profiles_count: number;
  observations_count: number;
  records: Array<Record<string, unknown>>;
  truncated: boolean;
  message?: string | null;
  workflow?: {
    step: "ocean" | "country";
    ocean?: string;
  } | null;
};

type ThreadSummary = {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  message_count: number;
};

type ChatMessage = {
  id: string;
  thread_id: string;
  role: "user" | "assistant";
  content: string;
  result?: QueryResult | null;
  created_at: string;
};

type ThreadDetail = {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  messages: ChatMessage[];
};

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
const examples = [
  "Show temperature and salinity between January and March 2025",
  "Find observations near 10°N, 75°E within 100 km",
  "Show temperature at pressure between 0 and 1000 dbar, latitude 5 to 20, longitude 60 to 85",
  "Retrieve all observations for float 6901838",
];
const oceans = ["Arctic Ocean", "Atlantic Ocean", "Indian Ocean", "Pacific Ocean", "Southern Ocean"];

function pretty(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function filtersSummary(filters: Filters): string[] {
  const items = [`Parameters: ${filters.parameters.join(", ")}`];
  if (filters.region) {
    const region = filters.region;
    if (region.latitude_min !== undefined && region.latitude_min !== null) {
      items.push(`Bounds: ${region.latitude_min}° to ${region.latitude_max}° latitude, ${region.longitude_min}° to ${region.longitude_max}° longitude`);
    } else if (region.center_latitude !== undefined) {
      items.push(`Within ${region.radius_km} km of ${region.center_latitude}°, ${region.center_longitude}°`);
    } else if (region.name) items.push(`Region: ${region.name}`);
  }
  if (filters.date_range) items.push(`Dates: ${filters.date_range.start} — ${filters.date_range.end}`);
  if (filters.pressure_range) items.push(`Pressure: ${filters.pressure_range.min}–${filters.pressure_range.max} ${filters.pressure_range.unit}`);
  if (filters.float_id) items.push(`Float: ${filters.float_id}`);
  if (filters.ocean) items.push(`Ocean: ${filters.ocean}`);
  if (filters.country) items.push(`Country EEZ: ${filters.country}`);
  items.push(`Maximum observations: ${filters.max_records}`);
  return items;
}

export default function Home() {
  const [prompt, setPrompt] = useState("");
  const [result, setResult] = useState<QueryResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [page, setPage] = useState(0);
  const [threads, setThreads] = useState<ThreadSummary[]>([]);
  const [activeThreadId, setActiveThreadId] = useState("");
  const [activeThread, setActiveThread] = useState<ThreadDetail | null>(null);
  const [view, setView] = useState<"table" | "chart" | "map">("table");
  const pageSize = 25;
  useEffect(() => {
    void refreshThreads();
  }, []);

  async function refreshThreads() {
    try {
      const response = await fetch(`${API_BASE}/api/threads`);
      if (response.ok) setThreads(await response.json() as ThreadSummary[]);
    } catch {
      // Thread history is optional; live search remains usable offline.
    }
  }

  async function openThread(threadId: string) {
    try {
      const response = await fetch(`${API_BASE}/api/threads/${threadId}`);
      if (!response.ok) throw new Error("Could not load that search.");
      const thread = await response.json() as ThreadDetail;
      setActiveThread(thread);
      setActiveThreadId(threadId);
      const latest = [...thread.messages].reverse().find((message) => message.role === "assistant" && message.result);
      setResult(latest?.result ?? null);
      setPage(0);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not load that search.");
    }
  }

  async function newThread() {
    setActiveThreadId("");
    setActiveThread(null);
    setResult(null);
    setPrompt("");
    setError("");
  }

  async function deleteThread(threadId: string) {
    try {
      const response = await fetch(`${API_BASE}/api/threads/${threadId}`, { method: "DELETE" });
      if (!response.ok) throw new Error("Could not delete that search.");
      if (activeThreadId === threadId) await newThread();
      await refreshThreads();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not delete that search.");
    }
  }
  const columns = useMemo(() => {
    if (!result?.records.length) return [];
    const preferred = ["float_id", "profile_id", "timestamp", "latitude", "longitude", "pres", "temp", "psal", "cycle_number"];
    const present = new Set(result.records.flatMap((record) => Object.keys(record)));
    return preferred.filter((field) => present.has(field)).concat(
      [...present].filter((field) => !preferred.includes(field) && field !== "units"),
    );
  }, [result]);
  const pageCount = result ? Math.ceil(result.records.length / pageSize) : 0;
  const visibleRecords = result?.records.slice(page * pageSize, (page + 1) * pageSize) ?? [];
  const chartPoints = useMemo(() => {
    if (!result) return [];
    return result.records.filter((record) =>
      typeof record.temp === "number" && typeof record.pres === "number"
    ).slice(0, 250);
  }, [result]);

  async function sendQuery(queryPrompt: string) {
    if (!queryPrompt.trim()) return;
    setLoading(true);
    setError("");
    setResult(null);
    setPage(0);
    try {
      let threadId = activeThreadId;
      if (!threadId) {
        const threadResponse = await fetch(`${API_BASE}/api/threads`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title: queryPrompt.trim().slice(0, 80) }),
        });
        if (!threadResponse.ok) throw new Error("Could not create a search thread.");
        const thread = await threadResponse.json() as ThreadDetail;
        threadId = thread.id;
        setActiveThreadId(threadId);
      }
      const response = await fetch(`${API_BASE}/api/threads/${threadId}/query`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt: queryPrompt }),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.detail ?? "The request failed.");
      setResult(body as QueryResult);
      setPrompt("");
      await openThread(threadId);
      await refreshThreads();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not reach FloatChat. Check that the backend is running.");
    } finally {
      setLoading(false);
    }
  }

  function submitQuery(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void sendQuery(prompt);
  }

  async function exportCsv() {
    if (!result?.records.length) return;
    setError("");
    try {
      const response = await fetch(`${API_BASE}/api/export/csv`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ records: result.records }),
      });
      if (!response.ok) {
        const body = await response.json();
        throw new Error(body.detail ?? "CSV export failed.");
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "floatchat-observations.csv";
      link.click();
      URL.revokeObjectURL(url);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "CSV export failed.");
    }
  }

  return (
    <main>
      <header className="topbar">
        <a className="brand" href="#" aria-label="FloatChat home">
          <span className="brand-mark" aria-hidden="true"><span /></span>
          <span>Float<span className="brand-light">Chat</span></span>
        </a>
        <div className="topbar-actions">
          <button className="new-thread-button" type="button" onClick={() => void newThread()}>＋ New search</button>
          <div className="source-status"><span className="status-dot" /> LIVE ARGO DATA</div>
        </div>
      </header>

      {threads.length > 0 && (
        <aside className="thread-history" aria-label="Saved searches">
          <span className="thread-history-label">RECENT SEARCHES</span>
          <div className="thread-list">
            {threads.slice(0, 6).map((thread) => (
              <button
                type="button"
                key={thread.id}
                className={thread.id === activeThreadId ? "thread-item active" : "thread-item"}
                onClick={() => void openThread(thread.id)}
              >
                <span>{thread.title}</span>
                <small>{thread.message_count} messages</small>
              </button>
            ))}
          </div>
        </aside>
      )}

      <section className="hero">
        <div className="hero-content">
          <div className="eyebrow"><span className="eyebrow-line" /> OCEAN DATA, MADE EXPLORABLE</div>
          <h1>Ask the ocean<br /><span>anything.</span></h1>
          <p className="hero-copy">Search real Argo float observations with a simple prompt.<br className="desktop-break" /> Your questions, grounded in live ocean data.</p>

          <form className="search-card" onSubmit={submitQuery}>
            <label htmlFor="ocean-query">
              {result?.workflow?.step === "country" ? "Which country’s EEZ should I search?" : "What would you like to discover?"}
            </label>
            <textarea
              id="ocean-query"
              value={prompt}
              onChange={(event) => setPrompt(event.target.value)}
              placeholder={
                result?.workflow?.step === "country"
                  ? "Enter a country name, for example India…"
                  : result?.workflow?.step === "ocean"
                    ? "Choose an ocean below or type its name…"
                    : "e.g. Show temperature and salinity in a given area and time…"
              }
              rows={3}
              maxLength={2000}
            />
            <div className="search-footer">
              <span className="input-hint"><span className="sparkle">✳</span> Natural language search</span>
              <button type="submit" disabled={loading || !prompt.trim()}>
                {loading ? <><span className="spinner" /> Searching</> : <>Explore data <span aria-hidden="true">→</span></>}
              </button>
            </div>
          </form>

          <div className="suggestions">
            <span className="suggestion-label">TRY ASKING</span>
            <div className="suggestion-list">
              {examples.map((example) => (
                <button key={example} type="button" onClick={() => setPrompt(example)}>{example}</button>
              ))}
            </div>
          </div>
        </div>
        <div className="hero-orbit orbit-one" /><div className="hero-orbit orbit-two" />
        <div className="depth-label depth-top">0 m <span>· SURFACE</span></div>
        <div className="depth-label depth-bottom">2000 m <span>· DEEP OCEAN</span></div>
        <div className="hero-coordinate">18° 24′ N&nbsp;&nbsp; 66° 07′ W</div>
      </section>

      {error && <div className="alert error-alert" role="alert">{error}</div>}

      {result && (
        <section className="results" aria-live="polite">
          <div className="results-heading">
            <div><div className="eyebrow"><span className="eyebrow-line" /> SEARCH RESULTS</div><h2>Your ocean data</h2></div>
            {result.records.length > 0 && <button className="export-button" onClick={exportCsv}><span aria-hidden="true">↓</span> Export CSV</button>}
          </div>
          <div className="result-prompt"><span className="quote-mark">“</span>{result.prompt}</div>
          <div className="filter-chips">{filtersSummary(result.filters).map((item) => <span className="filter-chip" key={item}>{item}</span>)}</div>
          {result.message && <div className={`alert ${result.records.length ? "info-alert" : "empty-alert"}`}>{result.message}</div>}
          {result.workflow?.step === "ocean" && (
            <div className="selection-panel">
              <span className="selection-label">SELECT AN OCEAN</span>
              <div className="selection-options">
                {oceans.map((ocean) => (
                  <button type="button" key={ocean} disabled={loading} onClick={() => void sendQuery(ocean)}>
                    {ocean}
                  </button>
                ))}
              </div>
            </div>
          )}
          {result.workflow?.step === "country" && (
            <div className="selection-panel country-prompt">
              <span className="selection-label">COUNTRY EEZ · {result.workflow.ocean}</span>
              <p>Enter a country name above. FloatChat will search mapped Exclusive Economic Zone waters intersecting the selected ocean.</p>
            </div>
          )}
          {result.records.length > 0 && (
            <>
              <div className="metrics">
                <div><strong>{result.profiles_count.toLocaleString()}</strong><span>PROFILES</span></div>
                <div><strong>{result.observations_count.toLocaleString()}</strong><span>OBSERVATIONS</span></div>
                <div className="retrieved"><span>DATA SOURCE</span><strong>Argovis API</strong><small>Retrieved {new Date(result.retrieved_at).toLocaleString()}</small></div>
              </div>
              <div className="view-tabs" role="tablist" aria-label="Result view">
                {(["table", "chart", "map"] as const).map((tab) => (
                  <button
                    type="button"
                    role="tab"
                    aria-selected={view === tab}
                    className={view === tab ? "active" : ""}
                    key={tab}
                    onClick={() => setView(tab)}
                  >
                    {tab === "table" ? "Data table" : tab === "chart" ? "Profile chart" : "Map"}
                  </button>
                ))}
              </div>
              {view === "table" && (
              <div className="table-wrap">
                <table>
                  <thead><tr>{columns.map((column) => {
                    const labels: Record<string, string> = { temp: "TEMPERATURE", psal: "SALINITY", pres: "PRESSURE" };
                    return <th key={column}>{labels[column] ?? column.replaceAll("_", " ").toUpperCase()}</th>;
                  })}</tr></thead>
                  <tbody>{visibleRecords.map((record, index) => (
                    <tr key={`${pretty(record.profile_id)}-${index}`}>
                      {columns.map((column) => {
                        const unitKey = column.toUpperCase();
                        const unit = (record.units as Record<string, string> | undefined)?.[unitKey];
                        return <td key={column}>{pretty(record[column])}{unit && record[column] !== null ? <span className="unit">{unit}</span> : null}</td>;
                      })}
                    </tr>
                  ))}</tbody>
                </table>
              </div>
              )}
              {view === "table" && pageCount > 1 && (
                <div className="pagination">
                  <span>Page {page + 1} of {pageCount}</span>
                  <div>
                    <button type="button" onClick={() => setPage((current) => Math.max(0, current - 1))} disabled={page === 0}>← Previous</button>
                    <button type="button" onClick={() => setPage((current) => Math.min(pageCount - 1, current + 1))} disabled={page + 1 >= pageCount}>Next →</button>
                  </div>
                </div>
              )}
              {view === "chart" && (
                <div className="chart-panel">
                  {chartPoints.length > 0 ? (
                    <svg viewBox="0 0 700 360" role="img" aria-label="Temperature profile by pressure">
                      {[0, 1, 2, 3, 4].map((tick) => (
                        <line key={`grid-${tick}`} x1="60" x2="680" y1={50 + tick * 62} y2={50 + tick * 62} className="chart-grid" />
                      ))}
                      {chartPoints.map((record, index) => {
                        const temperatures = chartPoints.map((point) => point.temp as number);
                        const pressures = chartPoints.map((point) => point.pres as number);
                        const minTemp = Math.min(...temperatures);
                        const maxTemp = Math.max(...temperatures);
                        const minPressure = Math.min(...pressures);
                        const maxPressure = Math.max(...pressures);
                        const tempRange = maxTemp - minTemp || 1;
                        const pressureRange = maxPressure - minPressure || 1;
                        const x = 60 + (((record.temp as number) - minTemp) / tempRange) * 620;
                        const y = 50 + (((record.pres as number) - minPressure) / pressureRange) * 260;
                        return <circle key={`${String(record.profile_id)}-${index}`} cx={x} cy={y} r="3" className="chart-point" />;
                      })}
                      <text x="60" y="340" className="chart-label">Temperature (°C)</text>
                      <text x="12" y="22" className="chart-label">Pressure (dbar) · surface at top</text>
                    </svg>
                  ) : <div className="empty-panel">No numeric temperature and pressure pairs are available.</div>}
                </div>
              )}
              {view === "map" && (
                <div className="map-panel">
                  <svg viewBox="0 0 720 360" role="img" aria-label="Map of observation locations">
                    <rect width="720" height="360" rx="8" className="map-ocean" />
                    {[120, 240, 360, 480, 600].map((x) => <line key={`lon-${x}`} x1={x} x2={x} y1="0" y2="360" className="map-grid" />)}
                    {[72, 144, 216, 288].map((y) => <line key={`lat-${y}`} x1="0" x2="720" y1={y} y2={y} className="map-grid" />)}
                    {result.records.map((record, index) => {
                      if (typeof record.longitude !== "number" || typeof record.latitude !== "number") return null;
                      const x = ((record.longitude + 180) / 360) * 720;
                      const y = ((90 - record.latitude) / 180) * 360;
                      return <circle key={`${String(record.profile_id)}-${index}`} cx={x} cy={y} r="4" className="map-point"><title>{`${record.latitude}, ${record.longitude}`}</title></circle>;
                    })}
                  </svg>
                  <p className="table-note">Markers use the observation latitude and longitude from the current capped result set.</p>
                </div>
              )}
              <p className="table-note">Measurements and units are returned by Argovis. Missing values are shown as —. Pressure is in dbar where supplied; it is not converted to depth.</p>
            </>
          )}
          <div className="source-note">Source: <a href="https://argovis-api.colorado.edu/docs/" target="_blank" rel="noreferrer">Argovis API documentation</a> · Search results reflect the live API response.</div>
        </section>
      )}

      <footer className="footer">
        <div className="footer-brand"><span className="brand-mark small" aria-hidden="true"><span /></span> FLOATCHAT</div>
        <span>Exploring the ocean, one profile at a time.</span>
        <a href="https://argovis.colorado.edu" target="_blank" rel="noreferrer">Powered by Argovis ↗</a>
      </footer>
    </main>
  );
}
