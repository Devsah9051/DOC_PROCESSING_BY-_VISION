import { useEffect, useState } from "react";
import { useJobStore } from "@/store/useJobStore";
import { LabelBadge } from "@/components/LabelBadge";
import { AuditLog, RawJson } from "@/components/AuditLog";
import { ContentTreeView } from "@/components/ContentTree";
import { getAuditLog } from "@/lib/api";
import { shortenHash, formatMs } from "@/utils/format";
import { ShieldCheck, Layers, List, Code, Shield, Database, FileJson, Network } from "lucide-react";

export function ResultView() {
  const result = useJobStore((s) => s.result);
  const [tab, setTab] = useState<"summary" | "sections" | "content" | "fields" | "tokens" | "structure" | "audit" | "raw">(
    "summary"
  );
  const [auditLog, setAuditLog] = useState<Awaited<ReturnType<typeof getAuditLog>> | null>(null);
  const [auditError, setAuditError] = useState<string | null>(null);
  const [auditLoading, setAuditLoading] = useState(false);

  useEffect(() => {
    if (tab !== "audit" || auditLog || auditError) return;
    let active = true;
    setAuditLoading(true);
    getAuditLog()
      .then((log) => {
        if (active) setAuditLog(log);
      })
      .catch((err: unknown) => {
        if (active) {
          setAuditError(err instanceof Error ? err.message : "Failed to load audit log");
        }
      })
      .finally(() => {
        if (active) setAuditLoading(false);
      });
    return () => {
      active = false;
    };
  }, [tab, auditLog, auditError]);

  if (!result) {
    return (
      <div role="alert" className="break-words rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-800">
        The completed job does not have a result payload available.
      </div>
    );
  }

  const tabs: { id: string; label: string; icon: React.ElementType }[] = [
    { id: "summary", label: "Summary", icon: ShieldCheck },
    { id: "sections", label: "Sections", icon: Layers },
    { id: "content", label: "Content Tree", icon: Network },
    { id: "fields", label: "Fields", icon: List },
    { id: "tokens", label: "Tokens", icon: Code },
    { id: "structure", label: "Structure", icon: Shield },
    { id: "audit", label: "Audit Log", icon: Database },
    { id: "raw", label: "Raw JSON", icon: FileJson },
  ];

  const verdict = result.verdict ?? {};
  const file_state = result.file_state ?? {};
  const structure_labels = result.structure_labels ?? [];
  const rule_flags = result.structure_rule_flags ?? [];
  const manipulation_flags = result.structure_manipulation_flags ?? [];
  const date_intervals = result.structure_date_intervals ?? [];
  const sections = result.sections ?? [];
  const fields = result.fields ?? [];
  const tokens = result.tokens ?? [];
  const conservation_ledger = result.structure_conservation_ledger ?? [];
  // Stage 5 canonical skills (sealed); fall back to raw word tokens for old results
  const normalised_tokens = result.normalised_tokens?.length
    ? result.normalised_tokens.map((t) => ({
        text: t.skill,
        canonical: t.canonical,
        provenance: t.provenance ?? "INFERRED",
        status: t.status ?? "UNMAPPED",
        related: t.related ?? [],
        confidence: t.confidence,
      }))
    : tokens.map((t: any) => ({
        text: t.text,
        canonical: t.canonical ?? t.text,
        provenance: t.provenance ?? "INFERRED",
        status: t.status ?? "UNMAPPED",
        related: t.related ?? [],
        confidence: t.confidence,
      }));

  return (
    <div className="safe-wrap flex min-w-0 flex-col gap-4 break-words">
      <div
        role="tablist"
        aria-label="Result views"
        className="flex min-w-0 gap-1 overflow-x-auto rounded-xl border border-ink-100 bg-white p-1 shadow-sm"
      >
        {tabs.map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => setTab(t.id as any)}
            role="tab"
            aria-selected={tab === t.id}
            className={`inline-flex shrink-0 items-center gap-2 rounded-lg px-3 py-2 text-xs font-medium transition ${
              tab === t.id
                ? "bg-brand-700 text-white shadow-sm"
                : "text-ink-500 hover:bg-ink-50 hover:text-ink-900"
            }`}
          >
            <t.icon className="h-3.5 w-3.5" />
            {t.label}
          </button>
        ))}
      </div>

      <div className="grid min-w-0 grid-cols-1 gap-3 rounded-xl border border-ink-100 bg-ink-50/70 p-3 text-xs sm:grid-cols-2 sm:items-start sm:p-4">
        <div className="flex min-w-0 flex-wrap items-center gap-1.5">
          <span className="mr-1 font-semibold text-ink-700">Provenance</span>
          {(["STATED", "NORMALIZED", "PROPOSED_AGREED", "INFERRED"] as const).map((value) => (
            <LabelBadge key={value} kind="provenance" value={value} size="xs" />
          ))}
        </div>
        <div className="flex min-w-0 flex-wrap items-center gap-1.5">
          <span className="mr-1 font-semibold text-ink-700">Status</span>
          {(["PRESENT", "UNMAPPED", "NOT_ACCEPTED", "MISSING"] as const).map((value) => (
            <LabelBadge key={value} kind="status" value={value} size="xs" />
          ))}
        </div>
      </div>

      <div className="min-w-0">
        {tab === "summary" && <SummaryPanel result={result} verdict={verdict} file_state={file_state} />}
        {tab === "sections" && <SectionsPanel sections={sections} date_intervals={date_intervals} />}
        {tab === "content" && <ContentTreeView tree={result.structure_content_tree} />}
        {tab === "fields" && <FieldsPanel fields={fields} labels={structure_labels} />}
        {tab === "tokens" && <TokensPanel tokens={normalised_tokens} />}
        {tab === "structure" && (
          <StructurePanel
            rule_flags={rule_flags}
            manipulation_flags={manipulation_flags}
            conservation_ledger={conservation_ledger}
            record_root={result.structure_record_root}
            pii_ref={result.structure_pii_ref}
            proposer={result.structure_proposer}
          />
        )}
        {tab === "audit" && (
          <div className="space-y-3">
            {auditLoading && <p role="status" className="text-sm text-ink-500">Loading audit log…</p>}
            {auditError && <p role="alert" className="break-words text-sm text-rose-700">{auditError}</p>}
            <AuditLog
              entries={auditLog?.entries ?? []}
              chainVerified={auditLog?.chain_verified ?? false}
            />
          </div>
        )}
        {tab === "raw" && <RawJson result={result} />}
      </div>
    </div>
  );
}

function verdictStatusColor(status: string): string {
  switch (status) {
    case "CLEAN": return "text-emerald-700 bg-emerald-50 border border-emerald-100";
    case "REVIEW": return "text-amber-700 bg-amber-50 border border-amber-100";
    case "QUARANTINE": return "text-rose-700 bg-rose-50 border border-rose-100";
    case "FAILED": return "text-ink-700 bg-ink-50 border border-ink-100";
    default: return "text-ink-500 bg-ink-50 border border-ink-100";
  }
}

function SummaryPanel({ result, verdict }: any) {
  return (
    <div className="min-w-0 space-y-5">
      <div className="grid min-w-0 grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard label="Verdict" value={verdict.status} score={verdict.score} />
        <StatCard label="Score" value={verdict.score} />
        <StatCard label="Rules" value={verdict.rules?.length ?? 0} />
        <StatCard label="Reasons" value={verdict.reasons?.length ?? 0} />
      </div>

      <section className="min-w-0 rounded-2xl border border-ink-100 bg-white p-4 shadow-sm sm:p-5">
        <h4 className="mb-4 text-xs font-semibold uppercase tracking-wider text-ink-900">Verdict details</h4>
        <div className="space-y-2">
          <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)] items-start gap-3 text-sm">
            <span className="text-ink-500">Status</span>
            <span className={`inline-flex max-w-full items-center justify-self-end break-words rounded-full px-2.5 py-1 text-[10px] font-semibold ${verdictStatusColor(verdict.status)}`}>
              {verdict.status ?? "—"}
            </span>
          </div>
          <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)] gap-3 text-sm">
            <span className="text-ink-500">Score</span>
            <span className="break-words text-right font-mono text-ink-900">{verdict.score ?? "—"}</span>
          </div>
          {verdict.rules?.length && (
            <div className="pt-2">
              <div className="text-xs font-semibold text-ink-700 mb-1">Rules</div>
              <div className="flex flex-wrap gap-1">
                {verdict.rules.map((r: string, i: number) => (
                  <span key={i} className="max-w-full break-words rounded-md border border-ink-200 bg-ink-50 px-2 py-1 text-[10px] text-ink-700">
                    {r}
                  </span>
                ))}
              </div>
            </div>
          )}
          {verdict.reasons?.length && (
            <div className="mt-2 min-w-0">
              <div className="text-xs font-semibold text-ink-700 mb-1">Reasons</div>
              <ul className="list-inside list-disc space-y-1 text-sm text-ink-700">
                {verdict.reasons.map((r: string, i: number) => (
                  <li key={i} className="break-words">{r}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </section>

      <section className="min-w-0 rounded-2xl border border-ink-100 bg-white p-4 shadow-sm sm:p-5">
        <h4 className="mb-4 text-xs font-semibold uppercase tracking-wider text-ink-900">Integrity (sealed)</h4>
        <div className="space-y-2 text-sm">
          <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)] gap-3">
            <span className="text-ink-500">Report hash (stage5_root)</span>
            <span className="break-all text-right font-mono text-[10px] text-ink-900">{shortenHash(result.report_hash)}</span>
          </div>
          <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)] gap-3">
            <span className="text-ink-500">Signature</span>
            <span className="break-all text-right font-mono text-[10px] text-ink-900">{shortenHash(result.signature)}</span>
          </div>
          <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)] gap-3">
            <span className="text-ink-500">Raw SHA-256</span>
            <span className="break-all text-right font-mono text-[10px] text-ink-900">{shortenHash(result.raw_sha256)}</span>
          </div>
          <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)] gap-3">
            <span className="text-ink-500">Sanitized SHA-256</span>
            <span className="break-all text-right font-mono text-[10px] text-ink-900">{shortenHash(result.sanitized_sha256)}</span>
          </div>
          <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)] gap-3">
            <span className="text-ink-500">Clean artifact SHA-256</span>
            <span className="break-all text-right font-mono text-[10px] text-ink-900">{shortenHash(result.clean_artifact_sha256)}</span>
          </div>
          <div className="mt-4 flex items-center gap-2 rounded-lg bg-emerald-50 px-3 py-2">
            <ShieldCheck className="w-4 h-4 text-emerald-600" />
            <span className="text-xs font-medium text-emerald-700">SEALED ✓</span>
          </div>
        </div>
      </section>

      <section className="min-w-0 rounded-2xl border border-ink-100 bg-white p-4 shadow-sm sm:p-5">
        <h4 className="mb-4 text-xs font-semibold uppercase tracking-wider text-ink-900">Timings &amp; versions</h4>
        <div className="grid grid-cols-1 gap-2 text-sm sm:grid-cols-2">
          {Object.entries(result.timings_ms ?? {}).map(([k, v]) => (
            <div key={k} className="flex min-w-0 items-center justify-between gap-3 rounded-lg bg-ink-50/70 px-3 py-2">
              <span className="min-w-0 break-words text-ink-500">{k}</span>
              <span className="font-mono text-ink-900">{formatMs(typeof v === "number" ? v : 0)}</span>
            </div>
          ))}
          <div className="flex min-w-0 items-center justify-between gap-3 rounded-lg bg-ink-50/70 px-3 py-2">
            <span className="min-w-0 break-words text-ink-500">Pipeline version</span>
            <span className="break-all text-right font-mono text-ink-900">{result.versions?.pipeline_version ?? "—"}</span>
          </div>
          <div className="flex min-w-0 items-center justify-between gap-3 rounded-lg bg-ink-50/70 px-3 py-2">
            <span className="min-w-0 break-words text-ink-500">Rules version</span>
            <span className="break-all text-right font-mono text-ink-900">{result.versions?.rules_version ?? "—"}</span>
          </div>
        </div>
      </section>
    </div>
  );
}

function StatCard({ label, value, score }: { label: string; value: any; score?: number }) {
  return (
    <div className="min-w-0 rounded-xl border border-ink-100 bg-white p-4 shadow-sm">
      <div className="text-[10px] font-bold uppercase tracking-wider text-ink-500">{label}</div>
      <div className="mt-1 break-words text-lg font-bold text-ink-900">{value ?? "—"}</div>
      {score != null && <div className="text-[10px] text-ink-400">score: {score}</div>}
    </div>
  );
}

function SectionsPanel({ sections, date_intervals }: any) {
  return (
    <div className="min-w-0 space-y-5">
      <section className="min-w-0 overflow-hidden rounded-2xl border border-ink-100 bg-white shadow-sm">
        <header className="flex flex-col gap-2 border-b border-ink-100 bg-gradient-to-r from-brand-50/70 to-white p-4 sm:flex-row sm:items-center sm:justify-between sm:px-5">
          <div className="min-w-0">
            <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-brand-700">Extracted content</p>
            <h4 className="mt-1 text-sm font-semibold text-ink-900">Sections</h4>
          </div>
          <span className="inline-flex w-fit items-center rounded-full border border-ink-200 bg-white px-2.5 py-1 text-xs font-medium text-ink-600">
            {sections.length} {sections.length === 1 ? "section" : "sections"}
          </span>
        </header>
        {sections.length ? (
          <div className="grid min-w-0 gap-3 p-3 sm:p-4">
          {sections.map((s: any, i: number) => (
            <article key={i} className="min-w-0 rounded-xl border border-ink-100 bg-ink-50/40 p-3 transition-colors hover:border-brand-200 hover:bg-white sm:p-4">
              <div className="flex min-w-0 flex-wrap items-start gap-2">
                <h5 className="min-w-0 flex-1 break-words text-sm font-semibold text-ink-900">
                  {s.name || `Section ${i + 1}`}
                </h5>
                {s.line_class && (
                  <span className="max-w-full break-words rounded-full border border-brand-100 bg-brand-50 px-2 py-0.5 text-[10px] font-medium text-brand-700">
                    {s.line_class}
                  </span>
                )}
              </div>
              <p className="mt-3 whitespace-pre-wrap break-words text-sm leading-6 text-ink-700">
                {s.text || "No section text available."}
              </p>
              <div className="mt-4 grid min-w-0 grid-cols-2 gap-2 border-t border-ink-100 pt-3 sm:grid-cols-3">
                <div className="min-w-0">
                  <div className="text-[10px] font-medium uppercase tracking-wide text-ink-400">Words</div>
                  <div className="mt-0.5 break-words text-xs font-medium text-ink-700">{s.word_ids?.length ?? 0}</div>
                </div>
                <div className="min-w-0">
                  <div className="text-[10px] font-medium uppercase tracking-wide text-ink-400">Lines</div>
                  <div className="mt-0.5 break-words text-xs font-medium text-ink-700">
                    {s.start_line ?? "—"}–{s.end_line ?? "—"}
                  </div>
                </div>
                <div className="min-w-0">
                  <div className="text-[10px] font-medium uppercase tracking-wide text-ink-400">Bounds</div>
                  <div className="mt-0.5 break-words font-mono text-[10px] text-ink-600">
                    {s.bbox?.length ? `[${s.bbox.map((n: any) => Math.round(n ?? 0)).join(", ")}]` : "—"}
                  </div>
                </div>
              </div>
            </article>
          ))}
          </div>
        ) : (
          <p className="p-5 text-sm text-ink-500">No sections were extracted.</p>
        )}
      </section>

      <section className="min-w-0 overflow-hidden rounded-2xl border border-ink-100 bg-white shadow-sm">
        <header className="flex items-center justify-between gap-3 border-b border-ink-100 px-4 py-3 sm:px-5">
          <h4 className="text-sm font-semibold text-ink-900">Date intervals</h4>
          <span className="shrink-0 text-xs text-ink-500">{date_intervals.length}</span>
        </header>
        <div className="grid min-w-0 gap-2 p-3 sm:p-4">
          {date_intervals.map((d: any, i: number) => (
            <div key={i} className="grid min-w-0 grid-cols-1 gap-2 rounded-xl border border-ink-100 bg-ink-50/50 p-3 text-sm sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center">
              <span className="min-w-0 break-words font-medium text-ink-800">{d.raw_text ?? "Date interval"}</span>
              <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 sm:justify-end">
                <span className="break-words text-xs text-ink-500">{d.start ?? "—"} <span aria-hidden="true">→</span> {d.end ?? "—"}</span>
                {d.is_present && (
                  <span className="w-fit rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700">
                    Present
                  </span>
                )}
              </div>
            </div>
          ))}
          {date_intervals.length === 0 && <p className="py-2 text-sm text-ink-500">No date intervals found.</p>}
        </div>
      </section>
    </div>
  );
}

function FieldsPanel({ fields, labels }: any) {
  const labelMap = Object.fromEntries(labels.map((l: any) => [l.field, l.label]));
  return (
    <div className="min-w-0 space-y-3">
      {fields.map((f: any, i: number) => {
        const label = labelMap[f.name] ?? "NOT_EVALUATED";
        return (
          <article key={i} className="grid min-w-0 grid-cols-1 gap-3 rounded-xl border border-ink-100 bg-white p-4 shadow-sm sm:grid-cols-[minmax(0,1fr)_auto] sm:items-start">
            <div className="min-w-0">
              <div className="break-words text-xs font-semibold uppercase tracking-wide text-ink-500">{f.name}</div>
              <div className="mt-1 whitespace-pre-wrap break-words text-sm leading-6 text-ink-800">{f.value ?? "—"}</div>
            </div>
            <div className="sm:justify-self-end">
              <LabelBadge kind="label" value={label} size="xs" />
            </div>
          </article>
        )})}
      {fields.length === 0 && (
        <div className="rounded-xl border border-dashed border-ink-200 px-4 py-10 text-center text-sm text-ink-500">No fields extracted.</div>
      )}
    </div>
  );
}

function TokensPanel({ tokens }: any) {
  return (
    <div className="min-w-0 space-y-3">
      <div className="min-w-0 overflow-x-auto rounded-xl border border-ink-100 bg-white shadow-sm">
        <table className="w-full min-w-[680px] border-collapse text-left text-sm">
          <thead className="sticky top-0 bg-ink-50">
            <tr className="border-b border-ink-100">
              <th className="px-3 py-3 text-[10px] font-bold uppercase text-ink-500">Text</th>
              <th className="px-3 py-3 text-[10px] font-bold uppercase text-ink-500">Canonical</th>
              <th className="px-3 py-3 text-[10px] font-bold uppercase text-ink-500">Provenance</th>
              <th className="px-3 py-3 text-[10px] font-bold uppercase text-ink-500">Status</th>
              <th className="px-3 py-3 text-[10px] font-bold uppercase text-ink-500">Confidence</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-ink-50">
            {tokens.map((t: any, i: number) => (
              <tr key={i} className="align-top transition-colors hover:bg-brand-50/40">
                <td className="max-w-xs break-words px-3 py-3 text-ink-700">{t.text}</td>
                <td className="max-w-xs break-words px-3 py-3 font-mono text-xs text-ink-900">{t.canonical}</td>
                <td className="px-3 py-3"><LabelBadge kind="provenance" value={t.provenance} size="xs" /></td>
                <td className="px-3 py-3"><LabelBadge kind="status" value={t.status} size="xs" /></td>
                <td className="px-3 py-3 text-ink-500">{t.confidence != null ? t.confidence.toFixed(2) : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {tokens.length === 0 && (
        <div className="text-center py-8 text-sm text-ink-500">No tokens.</div>
      )}
    </div>
  );
}

function StructurePanel({ rule_flags, manipulation_flags, conservation_ledger, record_root, pii_ref, proposer }: any) {
  return (
    <div className="min-w-0 space-y-5">
      <section className="min-w-0 rounded-2xl border border-ink-100 bg-white p-4 shadow-sm sm:p-5">
        <h4 className="mb-3 text-sm font-semibold text-ink-900">Rule flags</h4>
        <div className="flex flex-wrap gap-1">
          {rule_flags.length ? (
            rule_flags.map((f: string, i: number) => (
              <span key={i} className="max-w-full break-words rounded-md border border-rose-200 bg-rose-50 px-2 py-1 text-[10px] text-rose-700">
                {f}
              </span>
            ))
          ) : (
            <span className="text-[10px] text-ink-400 italic">None</span>
          )}
        </div>
      </section>

      <section className="min-w-0 rounded-2xl border border-ink-100 bg-white p-4 shadow-sm sm:p-5">
        <h4 className="mb-3 text-sm font-semibold text-ink-900">Manipulation flags (M1–M5)</h4>
        <div className="space-y-1">
          {manipulation_flags.length ? (
            manipulation_flags.map((mf: any, i: number) => (
              <div key={i} className="grid min-w-0 grid-cols-1 gap-2 rounded-lg border border-ink-100 p-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center">
                <div className="min-w-0">
                  <div className="break-words text-xs font-medium text-ink-900">{mf.flag_id}</div>
                  <div className="mt-1 break-words text-xs leading-5 text-ink-500">{mf.evidence}</div>
                </div>
                <span className="w-fit rounded-full bg-rose-50 px-2 py-1 text-[10px] font-bold text-rose-700">{mf.severity}</span>
              </div>
            ))
          ) : (
            <span className="text-[10px] text-ink-400 italic">None</span>
          )}
        </div>
      </section>

      <section className="min-w-0 rounded-2xl border border-ink-100 bg-white p-4 shadow-sm sm:p-5">
        <h4 className="mb-3 text-sm font-semibold text-ink-900">Seal &amp; ledger</h4>
        <div className="space-y-2 text-sm">
          <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)] gap-3">
            <span className="text-ink-500">Record root</span>
            <span className="break-all text-right font-mono text-[10px] text-ink-900">{shortenHash(record_root)}</span>
          </div>
          <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)] gap-3">
            <span className="text-ink-500">PII ref</span>
            <span className="break-all text-right font-mono text-[10px] text-ink-900">{shortenHash(pii_ref)}</span>
          </div>
          <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)] gap-3">
            <span className="text-ink-500">Ledger entries</span>
            <span className="text-right font-mono text-ink-900">{conservation_ledger.length}</span>
          </div>
          {proposer && (
            <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)] gap-3">
              <span className="text-ink-500">Proposer</span>
              <span className="break-words text-right text-[10px] text-ink-900">{proposer.proposer_id ?? "—"}</span>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
