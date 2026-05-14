'use client';

import { useState, useEffect, useCallback } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

// ─── Types ────────────────────────────────────────────────────────────────────

interface AggregateScores {
  citation_faithfulness: number | null;
  retrieval_recall: number | null;
  source_coverage: number | null;
  hallucination_risk_total: number;
  hallucination_flagged: number;
  avg_latency_ms: number;
}

interface Summary {
  total_queries: number;
  eval_queries: number;
  production_queries: number;
  aggregate_scores: AggregateScores;
  recent_faithfulness: number[];
}

interface QueryRow {
  id: string;
  timestamp: string;
  source: string;
  query: string;
  matter_id: string | null;
  citation_count: number;
  faithfulness: number | null;
  hallucination_risk: number;
  retrieval_recall: number | null;
  latency_ms: number;
}

interface TraceEvent {
  type: string;
  turn?: number;
  tool?: string;
  input?: Record<string, unknown>;
  result_preview?: unknown;
}

interface CitationDetail {
  citation: Record<string, string>;
  snippet: string;
  claim: string;
  score: number | null;
  reason?: string;
}

interface QueryDetail extends QueryRow {
  answer: string;
  citations: unknown[];
  trace: (TraceEvent | Record<string, unknown>)[];
  scores: {
    citation_faithfulness: number | null;
    retrieval_recall: number | null;
    source_coverage: number | null;
    hallucination_risk: number;
    latency_ms: number;
    citation_details: CitationDetail[];
  };
}

// ─── Formatting helpers ───────────────────────────────────────────────────────

function fmt(n: number | null | undefined, digits = 1): string {
  if (n == null) return '—';
  return n.toFixed(digits);
}

function fmtPct(n: number | null | undefined): string {
  if (n == null) return '—';
  return `${(n * 100).toFixed(1)}`;
}

function fmtTime(iso: string): string {
  try {
    const d = new Date(iso);
    return d.toLocaleString('en-US', {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    });
  } catch {
    return iso.slice(0, 16).replace('T', ' ');
  }
}

function truncate(s: string, n: number): string {
  return s.length > n ? s.slice(0, n) + '…' : s;
}

// ─── KPI tile ─────────────────────────────────────────────────────────────────

function KpiTile({
  label,
  value,
  sub,
  flagged = false,
}: {
  label: string;
  value: string;
  sub?: string;
  flagged?: boolean;
}) {
  return (
    <div className="border border-line-hairline p-6">
      <p
        className={`font-serif leading-none text-[32px] ${
          flagged ? 'text-accent-oxblood' : 'text-ink-primary'
        }`}
      >
        {value}
      </p>
      <p className="text-[11px] uppercase tracking-wider text-ink-muted font-sans mt-3">
        {label}
      </p>
      {sub && (
        <p className="text-[11px] text-ink-muted font-sans mt-1">{sub}</p>
      )}
    </div>
  );
}

// ─── Faithfulness mini-bar ────────────────────────────────────────────────────

function FaithBar({ score }: { score: number | null }) {
  if (score == null) {
    return <span className="text-[11px] font-mono text-ink-muted">—</span>;
  }
  return (
    <div className="flex items-center gap-2">
      <div className="w-14 h-[2px] bg-line-hairline relative flex-shrink-0">
        <div
          className="absolute inset-y-0 left-0 bg-ink-primary"
          style={{ width: `${Math.round(score * 100)}%` }}
        />
      </div>
      <span className="text-[11px] font-mono text-ink-muted tabular-nums">
        {Math.round(score * 100)}
      </span>
    </div>
  );
}

// ─── Sparkline ────────────────────────────────────────────────────────────────

function Sparkline({ data }: { data: number[] }) {
  if (data.length === 0) {
    return (
      <div className="h-14 border border-line-hairline flex items-center justify-center">
        <span className="text-[11px] text-ink-muted font-sans">no data</span>
      </div>
    );
  }

  const W = 600;
  const H = 44;
  const PAD = 4;

  const pts = data
    .map((v, i) => {
      const x = data.length === 1 ? W / 2 : (i / (data.length - 1)) * W;
      const y = H - v * (H - PAD * 2) - PAD;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');

  // Horizontal reference lines at 0.5 and 1.0
  const y50 = H - 0.5 * (H - PAD * 2) - PAD;
  const y100 = PAD;

  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      className="w-full"
      style={{ height: '56px' }}
      aria-hidden="true"
    >
      {/* 100% guide */}
      <line x1="0" y1={y100} x2={W} y2={y100} stroke="#E5E5E0" strokeWidth="0.5" />
      {/* 50% guide */}
      <line x1="0" y1={y50} x2={W} y2={y50} stroke="#E5E5E0" strokeWidth="0.5" />
      <polyline
        points={pts}
        fill="none"
        stroke="#4A4F5C"
        strokeWidth="1"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}

// ─── Trace viewer ─────────────────────────────────────────────────────────────

function TraceViewer({ trace }: { trace: (TraceEvent | Record<string, unknown>)[] }) {
  if (!trace || trace.length === 0) {
    return <p className="text-[12px] text-ink-muted font-sans italic">No trace recorded.</p>;
  }

  return (
    <div className="space-y-1.5">
      {trace.map((ev, i) => {
        const type = (ev as TraceEvent).type;
        const tool = (ev as TraceEvent).tool;

        if (type === 'tool_call' || (!type && 'input' in ev)) {
          const input = ((ev as TraceEvent).input ?? {}) as Record<string, unknown>;
          const inputStr = Object.entries(input)
            .map(([k, v]) => `${k}: ${JSON.stringify(v)}`)
            .join(', ');
          return (
            <div key={i} className="font-mono text-[11px] text-ink-secondary">
              <span className="text-ink-muted">→</span> {tool}
              {inputStr && (
                <span className="text-ink-muted"> ({truncate(inputStr, 120)})</span>
              )}
            </div>
          );
        }

        if (type === 'tool_result') {
          const preview = (ev as TraceEvent).result_preview;
          const count = Array.isArray(preview) ? preview.length : typeof preview === 'object' ? 1 : 0;
          return (
            <div key={i} className="font-mono text-[11px] text-ink-muted pl-3">
              ← {tool}: {count} result{count !== 1 ? 's' : ''}
            </div>
          );
        }

        return null;
      })}
    </div>
  );
}

// ─── Citation detail table ────────────────────────────────────────────────────

function CitationDetails({ details }: { details: CitationDetail[] }) {
  if (!details || details.length === 0) {
    return (
      <p className="text-[12px] text-ink-muted font-sans italic">
        No citation details recorded.
      </p>
    );
  }

  return (
    <div className="space-y-3">
      {details.map((d, i) => {
        const cit = d.citation;
        const label = cit.id
          ? `DMS: ${cit.id}${cit.passage ? ` ${cit.passage}` : ''}`
          : `Caselaw: ${cit.name || ''}`;
        const scored = d.score != null;
        const passed = d.score === 1;

        return (
          <div key={i} className="border border-line-hairline rounded-sm p-3">
            <div className="flex items-start justify-between gap-4 mb-2">
              <span className="font-mono text-[11px] text-ink-secondary">{label}</span>
              {scored ? (
                <span
                  className={`text-[10px] font-sans uppercase tracking-wider ${
                    passed ? 'text-ink-secondary' : 'text-accent-oxblood'
                  }`}
                >
                  {passed ? 'supported' : 'not supported'}
                </span>
              ) : (
                <span className="text-[10px] font-sans text-ink-muted">unverified</span>
              )}
            </div>
            {d.claim && (
              <p className="text-[12px] font-sans text-ink-primary leading-snug mb-2">
                <span className="text-ink-muted uppercase tracking-wider text-[10px]">Claim: </span>
                {d.claim}
              </p>
            )}
            {d.snippet && (
              <p className="text-[12px] font-sans text-ink-muted leading-snug">
                <span className="uppercase tracking-wider text-[10px]">Source: </span>
                {d.snippet}
              </p>
            )}
          </div>
        );
      })}
    </div>
  );
}

// ─── Expanded row detail ──────────────────────────────────────────────────────

function ExpandedDetail({ detail }: { detail: QueryDetail | null }) {
  if (!detail) {
    return (
      <tr>
        <td colSpan={7} className="border-b border-line-hairline px-8 py-6">
          <p className="text-sm text-ink-muted font-sans italic">Loading…</p>
        </td>
      </tr>
    );
  }

  const citDetails = detail.scores?.citation_details ?? [];

  return (
    <tr>
      <td
        colSpan={7}
        className="border-b border-line-hairline bg-canvas px-8 py-6"
      >
        <div className="max-w-3xl space-y-6">

          {/* Score strip */}
          <div className="flex gap-8 border-b border-line-hairline pb-4">
            {[
              ['Faithfulness', fmtPct(detail.scores?.citation_faithfulness) + '%'],
              ['Recall', fmtPct(detail.scores?.retrieval_recall) + '%'],
              ['Coverage', fmtPct(detail.scores?.source_coverage) + '%'],
              ['Latency', `${detail.scores?.latency_ms ?? 0}ms`],
            ].map(([lbl, val]) => (
              <div key={lbl}>
                <p className="font-serif text-base text-ink-primary">{val}</p>
                <p className="text-[10px] uppercase tracking-wider text-ink-muted font-sans">{lbl}</p>
              </div>
            ))}
          </div>

          {/* Answer */}
          <div>
            <p className="text-[10px] uppercase tracking-wider text-ink-muted font-sans mb-2">
              Answer
            </p>
            <div className="font-serif text-sm text-ink-primary leading-[1.6] max-h-60 overflow-y-auto border border-line-hairline rounded-sm p-4">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>{detail.answer || '—'}</ReactMarkdown>
            </div>
          </div>

          {/* Retrieval trace */}
          <div>
            <p className="text-[10px] uppercase tracking-wider text-ink-muted font-sans mb-2">
              Retrieval trace
            </p>
            <TraceViewer trace={detail.trace} />
          </div>

          {/* Citation faithfulness breakdown */}
          {citDetails.length > 0 && (
            <div>
              <p className="text-[10px] uppercase tracking-wider text-ink-muted font-sans mb-2">
                Citation faithfulness
              </p>
              <CitationDetails details={citDetails} />
            </div>
          )}
        </div>
      </td>
    </tr>
  );
}

// ─── Main page ────────────────────────────────────────────────────────────────

export default function TrustPage() {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [queries, setQueries] = useState<QueryRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [expandedDetail, setExpandedDetail] = useState<QueryDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const refresh = useCallback(() => {
    setLoading(true);
    Promise.all([
      fetch('http://localhost:8000/trust/summary').then(r => r.json()),
      fetch('http://localhost:8000/trust/queries').then(r => r.json()),
    ])
      .then(([s, q]) => {
        setSummary(s);
        setQueries(Array.isArray(q) ? q : []);
      })
      .catch(console.error)
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => { refresh(); }, [refresh]);

  const handleRowClick = async (id: string) => {
    if (expandedId === id) {
      setExpandedId(null);
      setExpandedDetail(null);
      return;
    }
    setExpandedId(id);
    setExpandedDetail(null);
    setDetailLoading(true);
    try {
      const detail = await fetch(`http://localhost:8000/trust/queries/${id}`).then(r => r.json());
      setExpandedDetail(detail);
    } catch (e) {
      console.error(e);
    } finally {
      setDetailLoading(false);
    }
  };

  const scores = summary?.aggregate_scores;
  const isEmpty = !loading && queries.length === 0;

  return (
    <div className="max-w-7xl mx-auto px-8 py-8 w-full">

      {/* Page header */}
      <div className="flex items-baseline justify-between mb-8">
        <h1 className="font-serif text-2xl text-ink-primary font-normal">
          Trust Console
        </h1>
        <button
          onClick={refresh}
          className="text-[11px] uppercase tracking-wider text-ink-muted font-sans hover:text-ink-primary transition-colors"
        >
          Refresh
        </button>
      </div>

      {/* KPI tiles */}
      <div className="grid grid-cols-4 gap-4 mb-8">
        <KpiTile
          label="Citation Faithfulness"
          value={scores?.citation_faithfulness != null ? `${fmtPct(scores.citation_faithfulness)}%` : '—'}
          sub={scores ? `${summary?.total_queries ?? 0} queries scored` : undefined}
        />
        <KpiTile
          label="Retrieval Recall"
          value={scores?.retrieval_recall != null ? `${fmtPct(scores.retrieval_recall)}%` : '—'}
          sub="Expected doc IDs retrieved"
        />
        <KpiTile
          label="Hallucination Risk"
          value={scores != null ? `${scores.hallucination_flagged} / ${summary?.total_queries ?? 0}` : '—'}
          sub="Queries with uncited claims"
          flagged={(scores?.hallucination_flagged ?? 0) > 0}
        />
        <KpiTile
          label="Avg Latency"
          value={scores?.avg_latency_ms ? `${(scores.avg_latency_ms / 1000).toFixed(1)}s` : '—'}
          sub="Agent wall-clock time"
        />
      </div>

      {/* Sparkline */}
      {(summary?.recent_faithfulness?.length ?? 0) > 0 && (
        <div className="border border-line-hairline mb-8">
          <div className="px-4 pt-3 pb-1 border-b border-line-hairline">
            <span className="text-[10px] uppercase tracking-wider text-ink-muted font-sans">
              Citation faithfulness — last {summary!.recent_faithfulness.length} queries
            </span>
          </div>
          <div className="px-4 py-2">
            <Sparkline data={summary!.recent_faithfulness} />
          </div>
          <div className="px-4 pb-2 flex justify-between">
            <span className="text-[10px] font-mono text-ink-muted">0%</span>
            <span className="text-[10px] font-mono text-ink-muted">100%</span>
          </div>
        </div>
      )}

      {/* Query log */}
      <div className="border border-line-hairline">
        <div className="px-6 py-3 border-b border-line-hairline">
          <span className="text-[10px] uppercase tracking-wider text-ink-muted font-sans">
            Query audit log
            {summary && (
              <span className="ml-3 text-ink-muted">
                {summary.production_queries} production · {summary.eval_queries} eval
              </span>
            )}
          </span>
        </div>

        {loading ? (
          <div className="px-6 py-8">
            <p className="font-serif italic text-ink-muted text-sm">Loading…</p>
          </div>
        ) : isEmpty ? (
          <div className="px-6 py-12 text-center">
            <p className="font-serif italic text-ink-muted text-base mb-2">
              No queries recorded yet.
            </p>
            <p className="text-[12px] text-ink-muted font-sans">
              Run a query in the Workspace, or run{' '}
              <code className="font-mono bg-accent-parchment px-1">python -m eval.runner</code>{' '}
              from the api/ directory.
            </p>
          </div>
        ) : (
          <table className="w-full border-collapse text-[12px]">
            <thead>
              <tr className="border-b border-line-hairline">
                {[
                  'Timestamp',
                  'Query',
                  'Matter',
                  'Faithfulness',
                  'Citations',
                  'Risk',
                  'Source',
                ].map(h => (
                  <th
                    key={h}
                    className="text-left text-[10px] uppercase tracking-wider text-ink-muted font-sans px-4 py-2 font-normal"
                  >
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {queries.map(row => (
                <>
                  <tr
                    key={row.id}
                    onClick={() => handleRowClick(row.id)}
                    className={[
                      'border-b border-line-hairline cursor-pointer transition-colors',
                      expandedId === row.id
                        ? 'bg-accent-parchment/60'
                        : 'hover:bg-canvas',
                    ].join(' ')}
                  >
                    <td className="px-4 py-2.5 font-mono text-[11px] text-ink-muted whitespace-nowrap">
                      {fmtTime(row.timestamp)}
                    </td>
                    <td className="px-4 py-2.5 font-serif text-[12px] text-ink-primary max-w-[300px]">
                      {truncate(row.query, 72)}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-[11px] text-ink-muted">
                      {row.matter_id ?? '—'}
                    </td>
                    <td className="px-4 py-2.5">
                      <FaithBar score={row.faithfulness} />
                    </td>
                    <td className="px-4 py-2.5 font-mono text-[11px] text-ink-muted text-center">
                      {row.citation_count}
                    </td>
                    <td className="px-4 py-2.5 text-center">
                      {row.hallucination_risk > 0 && (
                        <span
                          className="inline-block w-1.5 h-1.5 bg-accent-oxblood"
                          title={`${row.hallucination_risk} uncited claim(s)`}
                        />
                      )}
                    </td>
                    <td className="px-4 py-2.5 font-sans text-[10px] uppercase tracking-wider text-ink-muted">
                      {row.source}
                    </td>
                  </tr>

                  {expandedId === row.id && (
                    <ExpandedDetail
                      key={`${row.id}-detail`}
                      detail={detailLoading ? null : expandedDetail}
                    />
                  )}
                </>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
