'use client';

import { useState, useEffect, useRef, useCallback } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { Components } from 'react-markdown';
import sampleQueries from '../../data/sample-queries.json';

// ─── Types ───────────────────────────────────────────────────────────────────

interface Matter {
  matter_id: string;
  name: string;
  partner_name: string;
  status: string;
  contract_count: number;
}

interface Message {
  id: string;
  role: 'user' | 'counsel';
  content: string;
}

interface SourceCard {
  id: string;
  title: string;
  doc_type: string;
  snippet: string;
  citation?: string;
}

// ─── SSE parser ──────────────────────────────────────────────────────────────

function parseSSEBlock(block: string): { event: string; data: string } | null {
  let event = '';
  const dataLines: string[] = [];
  for (const line of block.split('\n')) {
    if (line.startsWith('event: ')) event = line.slice(7).trim();
    else if (line.startsWith('data: ')) dataLines.push(line.slice(6));
  }
  if (!event || dataLines.length === 0) return null;
  return { event, data: dataLines.join('\n') };
}

// ─── Citation pre-processing ──────────────────────────────────────────────────
// Convert [DMS:id §passage] and [Caselaw:name] to `cite:TYPE:content` so they
// survive the markdown parser and land in the code component for badge rendering.

function preprocessCitations(text: string): string {
  return text.replace(/\[(DMS|Caselaw):([^\]]+)\]/g, '`cite:$1:$2`');
}

// ─── Markdown components ──────────────────────────────────────────────────────

const mdComponents: Components = {
  h2: ({ children }) => (
    <h2 className="font-serif font-normal text-xl text-ink-primary mt-7 mb-2 leading-snug">
      {children}
    </h2>
  ),
  h3: ({ children }) => (
    <h3 className="font-serif font-normal text-lg text-ink-primary mt-5 mb-1.5 leading-snug">
      {children}
    </h3>
  ),
  h4: ({ children }) => (
    <h4 className="font-serif font-normal text-base text-ink-primary mt-4 mb-1 leading-snug">
      {children}
    </h4>
  ),
  p: ({ children }) => (
    <p className="leading-[1.6] text-ink-primary mb-3 last:mb-0">{children}</p>
  ),
  strong: ({ children }) => (
    <strong className="font-medium text-ink-primary">{children}</strong>
  ),
  em: ({ children }) => <em className="italic">{children}</em>,
  ul: ({ children }) => (
    <ul className="list-disc list-outside ml-5 mb-3 space-y-1">{children}</ul>
  ),
  ol: ({ children }) => (
    <ol className="list-decimal list-outside ml-5 mb-3 space-y-1">{children}</ol>
  ),
  li: ({ children }) => (
    <li className="leading-[1.6] text-ink-primary text-base">{children}</li>
  ),
  blockquote: ({ children }) => (
    <blockquote className="border-l-2 border-line-strong pl-4 text-ink-secondary italic my-3">
      {children}
    </blockquote>
  ),
  hr: () => <hr className="border-line-hairline my-5" />,
  table: ({ children }) => (
    <div className="overflow-x-auto mb-4">
      <table className="border-collapse w-full text-sm">{children}</table>
    </div>
  ),
  thead: ({ children }) => <thead>{children}</thead>,
  tbody: ({ children }) => <tbody>{children}</tbody>,
  tr: ({ children }) => (
    <tr className="border-b border-line-hairline">{children}</tr>
  ),
  th: ({ children }) => (
    <th className="font-serif font-medium text-left px-3 py-2 border border-line-hairline text-ink-primary bg-canvas text-sm">
      {children}
    </th>
  ),
  td: ({ children }) => (
    <td className="text-sm font-sans px-3 py-2 border border-line-hairline text-ink-secondary">
      {children}
    </td>
  ),
  pre: ({ children }) => (
    <pre className="font-mono text-sm bg-accent-parchment border border-line-hairline rounded-sm p-4 overflow-x-auto mb-3">
      {children}
    </pre>
  ),
  code: ({ children, className }) => {
    const raw = String(children).trim();

    // Citation badge: `cite:DMS:id §passage` or `cite:Caselaw:name`
    const cite = raw.match(/^cite:(DMS|Caselaw):(.+)$/);
    if (cite) {
      return (
        <sup>
          <span
            className="text-xs text-accent-oxblood ml-0.5 cursor-pointer hover:underline font-sans not-italic"
            title={cite[2]}
          >
            [{cite[2]}]
          </span>
        </sup>
      );
    }

    // Regular inline or fenced code
    return (
      <code
        className={[
          'font-mono text-[13px] bg-accent-parchment px-1 rounded-sm',
          className ?? '',
        ].join(' ')}
      >
        {children}
      </code>
    );
  },
};

// ─── Markdown message wrapper ─────────────────────────────────────────────────

function MarkdownMessage({
  text,
  streaming = false,
}: {
  text: string;
  streaming?: boolean;
}) {
  return (
    <div className="max-w-[80%] font-serif text-base text-ink-primary">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={mdComponents}>
        {preprocessCitations(text)}
      </ReactMarkdown>
      {streaming && (
        <span
          className="inline-block w-[2px] h-[14px] bg-ink-primary ml-0.5 align-middle translate-y-[-1px]"
          style={{ animation: 'blink 1s step-end infinite' }}
        />
      )}
    </div>
  );
}

// ─── Doc-type badge ───────────────────────────────────────────────────────────

function DocBadge({ type }: { type: string }) {
  return (
    <span className="inline-block text-[10px] uppercase tracking-wider text-ink-muted border border-line-hairline rounded-sm px-1.5 py-0.5">
      {type}
    </span>
  );
}

// ─── Main page ────────────────────────────────────────────────────────────────

export default function WorkspacePage() {
  const [matters, setMatters] = useState<Matter[]>([]);
  const [selectedMatterId, setSelectedMatterId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [streamingText, setStreamingText] = useState('');
  const [isStreaming, setIsStreaming] = useState(false);
  const [sources, setSources] = useState<SourceCard[]>([]);
  const [inputValue, setInputValue] = useState('');
  const [inputFocused, setInputFocused] = useState(false);

  const streamingTextRef = useRef('');
  const isStreamingRef = useRef(false);
  const lastToolRef = useRef('');
  const conversationEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    fetch('http://localhost:8000/matters')
      .then(r => r.json())
      .then(data => setMatters(data.matters ?? data))
      .catch(console.error);
  }, []);

  useEffect(() => {
    conversationEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, streamingText]);

  const selectedMatter = matters.find(m => m.matter_id === selectedMatterId) ?? null;

  const finalizeStream = useCallback(() => {
    const text = streamingTextRef.current;
    if (text) {
      setMessages(prev => [
        ...prev,
        { id: `c-${Date.now()}`, role: 'counsel', content: text },
      ]);
    }
    streamingTextRef.current = '';
    setStreamingText('');
    isStreamingRef.current = false;
    setIsStreaming(false);
  }, []);

  const submitQuery = useCallback(
    async (query: string) => {
      if (!query.trim() || isStreamingRef.current) return;

      isStreamingRef.current = true;
      setIsStreaming(true);
      setStreamingText('');
      streamingTextRef.current = '';
      setSources([]);

      setMessages(prev => [
        ...prev,
        { id: `u-${Date.now()}`, role: 'user', content: query },
      ]);
      setInputValue('');

      try {
        const res = await fetch('http://localhost:8000/query', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            query,
            ...(selectedMatterId ? { matter_id: selectedMatterId } : {}),
          }),
        });

        if (!res.body) throw new Error('No response body');

        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buf = '';

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;

          buf += decoder.decode(value, { stream: true });

          let boundary: number;
          while ((boundary = buf.indexOf('\n\n')) !== -1) {
            const block = buf.slice(0, boundary);
            buf = buf.slice(boundary + 2);

            const parsed = parseSSEBlock(block);
            if (!parsed) continue;
            const { event, data } = parsed;

            if (event === 'token') {
              const { token } = JSON.parse(data) as { token: string };
              streamingTextRef.current += token;
              setStreamingText(streamingTextRef.current);
            } else if (event === 'trace') {
              const trace = JSON.parse(data) as {
                type: string;
                tool?: string;
                result_preview?: Array<{
                  chunk_id: string;
                  title: string;
                  snippet: string;
                }>;
              };

              if (trace.type === 'tool_call' && trace.tool) {
                lastToolRef.current = trace.tool;
              } else if (
                trace.type === 'tool_result' &&
                Array.isArray(trace.result_preview)
              ) {
                const tool = lastToolRef.current;
                const docType =
                  tool === 'search_dms' ? 'CONTRACT'
                  : tool === 'search_caselaw' ? 'CASELAW'
                  : tool === 'get_matter' ? 'MATTER'
                  : 'DOCUMENT';

                setSources(prev => {
                  const next = [...prev];
                  for (const item of trace.result_preview!) {
                    if (!next.some(s => s.id === item.chunk_id)) {
                      next.push({
                        id: item.chunk_id,
                        title: item.title,
                        doc_type: docType,
                        snippet: item.snippet,
                      });
                    }
                  }
                  return next;
                });
              }
            } else if (event === 'done' || event === 'error') {
              finalizeStream();
            }
          }
        }

        if (isStreamingRef.current) finalizeStream();
      } catch (err) {
        console.error(err);
        finalizeStream();
      }
    },
    [selectedMatterId, finalizeStream],
  );

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      submitQuery(inputValue);
    }
  };

  const isEmpty = messages.length === 0 && !isStreaming;

  return (
    <div className="flex h-[calc(100vh-9rem)] max-w-7xl mx-auto w-full">

      {/* ── Left rail — Matter selector ───────────────────────────────────── */}
      <aside className="w-[260px] shrink-0 border-r border-line-hairline flex flex-col overflow-hidden">
        <div className="px-4 pt-5 pb-3 shrink-0">
          <span className="text-xs uppercase tracking-wider text-ink-muted">Matters</span>
        </div>
        <div className="flex-1 overflow-y-auto">
          <MatterRow
            label="All matters"
            sub=""
            selected={selectedMatterId === null}
            onClick={() => setSelectedMatterId(null)}
          />
          {matters.map(m => (
            <MatterRow
              key={m.matter_id}
              label={m.name}
              sub={`${m.partner_name} · ${m.status}`}
              selected={selectedMatterId === m.matter_id}
              onClick={() => setSelectedMatterId(m.matter_id)}
            />
          ))}
        </div>
      </aside>

      {/* ── Center — Conversation ─────────────────────────────────────────── */}
      <div className="flex-1 flex flex-col overflow-hidden">

        {selectedMatter && (
          <div className="shrink-0 px-8 py-2 border-b border-line-hairline bg-elevated">
            <p className="text-xs text-ink-muted font-sans">
              Working in:{' '}
              <span className="text-ink-secondary">
                {selectedMatter.matter_id} &mdash; {selectedMatter.name}
              </span>
            </p>
          </div>
        )}

        <div className="flex-1 overflow-y-auto px-8 py-6">
          {isEmpty && (
            <div className="flex items-center justify-center h-full">
              <p className="font-serif italic text-ink-muted text-base">
                Ask a question to begin.
              </p>
            </div>
          )}

          <div className="space-y-6">
            {messages.map(msg =>
              msg.role === 'user' ? (
                <div key={msg.id} className="flex justify-end">
                  <div className="max-w-[70%] bg-accent-navy text-white font-sans text-sm rounded-sm px-4 py-3 leading-relaxed">
                    {msg.content}
                  </div>
                </div>
              ) : (
                <div key={msg.id} className="flex justify-start">
                  <MarkdownMessage text={msg.content} />
                </div>
              )
            )}

            {isStreaming && (
              <div className="flex justify-start">
                {streamingText === '' ? (
                  <p className="font-serif italic text-ink-muted text-base">
                    Counsel is thinking...
                  </p>
                ) : (
                  <MarkdownMessage text={streamingText} streaming />
                )}
              </div>
            )}

            <div ref={conversationEndRef} />
          </div>
        </div>

        {/* Input area */}
        <div className="shrink-0 border-t border-line-hairline px-8 py-5 bg-elevated">
          <label className="block text-xs font-serif text-ink-muted mb-2 select-none">
            Ask Counsel
          </label>
          <div className="relative">
            <textarea
              value={inputValue}
              onChange={e => setInputValue(e.target.value)}
              onKeyDown={handleKeyDown}
              onFocus={() => setInputFocused(true)}
              onBlur={() => setInputFocused(false)}
              disabled={isStreaming}
              placeholder="Ask a legal question..."
              style={{
                height: inputFocused || inputValue.length > 0 ? '80px' : '42px',
                transition: 'height 0.15s ease',
              }}
              className={[
                'w-full resize-none overflow-hidden bg-canvas border border-line-hairline rounded-sm',
                'font-sans text-sm text-ink-primary placeholder:text-ink-muted',
                'px-4 py-3 outline-none focus:border-ink-secondary',
                'disabled:opacity-50 disabled:cursor-not-allowed',
              ].join(' ')}
            />
            {inputFocused && (
              <span className="absolute right-3 bottom-3 text-[10px] text-ink-muted font-sans select-none pointer-events-none">
                Return to send
              </span>
            )}
          </div>

          {isEmpty && (
            <div className="mt-4">
              <p className="text-[11px] text-ink-muted font-sans uppercase tracking-wider mb-2 select-none">
                Try these
              </p>
              <div className="flex flex-wrap gap-2">
                {sampleQueries.map(q => (
                  <button
                    key={q.id}
                    onClick={() => submitQuery(q.text)}
                    className="text-[12px] text-ink-secondary font-sans border border-line-hairline rounded-sm px-3 py-1.5 text-left hover:border-accent-navy hover:text-ink-primary transition-colors"
                  >
                    {q.text}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* ── Right rail — Sources ──────────────────────────────────────────── */}
      <aside className="w-[320px] shrink-0 border-l border-line-hairline flex flex-col overflow-hidden">
        <div className="px-4 pt-5 pb-3 shrink-0">
          <span className="text-xs uppercase tracking-wider text-ink-muted">Sources</span>
        </div>
        <div className="flex-1 overflow-y-auto px-4 pb-4 space-y-3">
          {sources.length === 0 ? (
            <p className="font-serif italic text-ink-muted text-sm leading-relaxed mt-1">
              Sources will appear here as Counsel reads.
            </p>
          ) : (
            sources.map(src => (
              <div key={src.id} className="border border-line-hairline rounded-sm p-3">
                <p className="font-serif text-sm text-ink-primary leading-snug mb-2">
                  {src.title}
                </p>
                <DocBadge type={src.doc_type} />
                <p className="text-[13px] text-ink-secondary font-sans leading-snug mt-2 line-clamp-3">
                  {src.snippet}
                </p>
                {src.citation && (
                  <p className="font-mono text-[11px] text-ink-muted mt-2">{src.citation}</p>
                )}
              </div>
            ))
          )}
        </div>
      </aside>
    </div>
  );
}

// ─── Sub-components ───────────────────────────────────────────────────────────

function MatterRow({
  label,
  sub,
  selected,
  onClick,
}: {
  label: string;
  sub: string;
  selected: boolean;
  onClick: () => void;
}) {
  return (
    <button
      onClick={onClick}
      className={[
        'w-full text-left px-4 py-3 border-b border-line-hairline transition-colors border-l-2',
        selected
          ? 'bg-accent-parchment border-l-accent-navy'
          : 'border-l-transparent hover:bg-accent-parchment/40',
      ].join(' ')}
    >
      <p className="font-serif text-sm text-ink-primary leading-snug">{label}</p>
      {sub && (
        <p className="text-xs text-ink-muted font-sans mt-0.5 capitalize">{sub}</p>
      )}
    </button>
  );
}
