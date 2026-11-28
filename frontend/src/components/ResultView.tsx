import { useState } from "react";
import { useJobStore } from "@/store/useJobStore";
import { LabelBadge } from "@/components/LabelBadge";
import { AuditLog, RawJson } from "@/components/AuditLog";
import { formatBytes, shortenHash, formatMs } from "@/utils/format";
import { ShieldCheck, FileText, Layers, List, Code, Shield, Database, FileJson } from "lucide-react";

export function ResultView() {
  const result = useJobStore((s) => s.result);
  const fileCard = useJobStore((s) => s.fileCard);
  const [tab, setTab] = useState<"summary" | "sections" | "fields" | "tokens" | "structure" | "audit" | "raw">(
    "summary"
  );

  if (!result) return null;

  const tabs: { id: string; label: string; icon: React.ElementType }[] = [
    { id: "summary", label: "Summary", icon: ShieldCheck },
    { id: "sections", label: "Sections", icon: Layers },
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
  const normalised_tokens = tokens.map((t: any) => ({
    text: t.text,
    canonical: t.canonical ?? t.text,
    provenance: t.provenance ?? "INFERRED",
    status: t.status ?? "UNMAPPED",
    related: t.related ?? [],
    confidence: t.confidence,
  }));

  return (
    <div className="flex flex-col gap-4">
      {/* File card remains */}
      <div className="glass-panel p-4 flex items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <FileText className="w-5 h-5 text-brand-600" />
          <div>
            <div className="text-sm font-medium text-ink-900">{fileCard?.filename}</div>
            <div className="text-xs text-ink-500">{fileCard?.content_type} • {formatBytes(fileCard?.size ?? 0)}</div>
          </div>
        </div>
        <div className="text-right">
          <div className="text-xs font-mono text-ink-500">SHA-256</div>
          <div className="text-xs font-mono text-ink-900 truncate max-w-[200px] title={result.raw_sha256}">
            {shortenHash(result.raw_sha256, 56)}
          </div>
        </div>
        <div className={`text-[11px] font-bold uppercase tracking-wider px-2 py-1 rounded-md ${verdictStatusColor(verdict.status)}`}>
          {verdict.status}
        </div>
      </div>

      {/* Tabs */}
      <div className="overflow-x-auto whitespace-nowrap pb-1 border-b border-ink-100 scrollbar-hide">
        {tabs.map((t) => (
          <button
            key={t.id}
            onClick={() => setTab(t.id as any)}
            className={`flex items-center gap-2 px-3 py-2 text-xs font-medium rounded-md transition ${
              tab === t.id
                ? "bg-brand-50 text-brand-700 border border-brand-100"
                : "text-ink-500 hover:bg-ink-50"
            }`}
          >
            <t.icon className={`w-3 h-3 ${tab === t.id ? "text-brand-700" : "text-ink-400"}`} />
            {t.label}
          </button>
        ))}
      </div>

      {/* Tab panels */}
      <div className="flex-1 overflow-y-auto">
        {tab === "summary" && <SummaryPanel result={result} verdict={verdict} file_state={file_state} />}
        {tab === "sections" && <SectionsPanel sections={sections} date_intervals={date_intervals} />}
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
          <AuditLog entries={[]} chainVerified={false} />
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
    <div className="space-y-5">
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
        <StatCard label="Verdict" value={verdict.status} score={verdict.score} />
        <StatCard label="Score" value={verdict.score} />
        <StatCard label="Rules" value={verdict.rules?.length ?? 0} />
        <StatCard label="Reasons" value={verdict.reasons?.length ?? 0} />
      </div>

      <div className="rounded-xl border border-ink-100 bg-white p-4">
        <h4 className="text-xs font-semibold text-ink-900 uppercase tracking-wider mb-3">Verdict details</h4>
        <div className="space-y-2">
          <div className="flex justify-between text-sm">
            <span className="text-ink-500">Status</span>
            <span className={`font-medium ${verdictStatusColor(verdict.status)}`}>{verdict.status}</span>
          </div>
          <div className="flex justify-between text-sm">
            <span className="text-ink-500">Score</span>
            <span className="font-mono text-ink-900">{verdict.score}</span>
          </div>
          {verdict.rules?.length && (
            <div>
              <div className="text-xs font-semibold text-ink-700 mb-1">Rules</div>
              <div className="flex flex-wrap gap-1">
                {verdict.rules.map((r: string, i: number) => (
                  <span key={i} className="text-[10px] border border-ink-200 bg-ink-50 text-ink-700 px-2 py-0.5 rounded">
                    {r}
                  </span>
                ))}
              </div>
            </div>
          )}
          {verdict.reasons?.length && (
            <div className="mt-2">
              <div className="text-xs font-semibold text-ink-700 mb-1">Reasons</div>
              <ul className="list-disc list-inside text-sm text-ink-700 space-y-1">
                {verdict.reasons.map((r: string, i: number) => (
                  <li key={i}>{r}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>

      <div className="rounded-xl border border-ink-100 bg-white p-4">
        <h4 className="text-xs font-semibold text-ink-900 uppercase tracking-wider mb-3">Integrity (sealed)</h4>
        <div className="space-y-2 text-sm">
          <div className="flex justify-between">
            <span className="text-ink-500">Report hash (stage5_root)</span>
            <span className="font-mono text-[10px] text-ink-900 truncate max-w-[60%]">{shortenHash(result.report_hash)}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-ink-500">Signature</span>
            <span className="font-mono text-[10px] text-ink-900 truncate max-w-[60%]">{shortenHash(result.signature)}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-ink-500">Raw SHA-256</span>
            <span className="font-mono text-[10px] text-ink-900 truncate max-w-[60%]">{shortenHash(result.raw_sha256)}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-ink-500">Sanitized SHA-256</span>
            <span className="font-mono text-[10px] text-ink-900 truncate max-w-[60%]">{shortenHash(result.sanitized_sha256)}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-ink-500">Clean artifact SHA-256</span>
            <span className="font-mono text-[10px] text-ink-900 truncate max-w-[60%]">{shortenHash(result.clean_artifact_sha256)}</span>
          </div>
          <div className="flex items-center gap-2 mt-3">
            <ShieldCheck className="w-4 h-4 text-emerald-600" />
            <span className="text-xs font-medium text-emerald-700">SEALED ✓</span>
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-ink-100 bg-white p-4">
        <h4 className="text-xs font-semibold text-ink-900 uppercase tracking-wider mb-3">Timings &amp; versions</h4>
        <div className="grid grid-cols-2 gap-3 text-sm">
          {Object.entries(result.timings_ms ?? {}).map(([k, v]) => (
            <div key={k} className="flex justify-between">
              <span className="text-ink-500">{k}</span>
              <span className="font-mono text-ink-900">{formatMs(typeof v === "number" ? v : 0)}</span>
            </div>
          ))}
          <div className="flex justify-between">
            <span className="text-ink-500">Pipeline version</span>
            <span className="font-mono text-ink-900">{result.versions?.pipeline_version}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-ink-500">Rules version</span>
            <span className="font-mono text-ink-900">{result.versions?.rules_version}</span>
          </div>
        </div>
      </div>
    </div>
  );
}

function StatCard({ label, value, score }: { label: string; value: any; score?: number }) {
  return (
    <div className="rounded-lg border border-ink-100 bg-white p-3">
      <div className="text-[10px] font-bold uppercase tracking-wider text-ink-500">{label}</div>
      <div className="text-lg font-bold text-ink-900 mt-1">{value}</div>
      {score != null && <div className="text-[10px] text-ink-400">score: {score}</div>}
    </div>
  );
}

function SectionsPanel({ sections, date_intervals }: any) {
  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-ink-100 bg-white p-4">
        <h4 className="text-xs font-semibold text-ink-900 uppercase tracking-wider mb-3">Sections ({sections.length})</h4>
        <div className="space-y-2">
          {sections.map((s: any, i: number) => (
            <div key={i} className="p-3 rounded border border-ink-100">
              <div className="flex justify-between items-start">
                <div className="flex-1">
                  <div className="text-sm font-medium text-ink-900">{s.name}</div>
                  <div className="text-[10px] text-ink-500 mt-0.5">
                    {s.line_class} • {s.word_ids.length} words • lines {s.start_line}–{s.end_line}
                  </div>
                  <div className="text-sm text-ink-700 mt-1 truncate">{s.text}</div>
                </div>
                <div className="text-xs font-mono text-ink-400">
                  {`[${s.bbox?.map((n: any) => Math.round(n ?? 0)).join(", ")}]`}
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="rounded-xl border border-ink-100 bg-white p-4">
        <h4 className="text-xs font-semibold text-ink-900 uppercase tracking-wider mb-3">Date intervals ({date_intervals.length})</h4>
        <div className="space-y-1">
          {date_intervals.map((d: any, i: number) => (
            <div key={i} className="flex justify-between items-center p-2 rounded border border-ink-50 bg-ink-50 text-sm">
              <span className="font-medium">{d.raw_text}</span>
              <span className="text-ink-500">{d.start ?? "—"} → {d.end ?? "—"}</span>
              <span className={`text-[10px] ${d.is_present ? "text-emerald-600" : "text-ink-500"}`}>
                {d.is_present ? "Present" : ""}
              </span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

function FieldsPanel({ fields, labels }: any) {
  const labelMap = Object.fromEntries(labels.map((l: any) => [l.field, l.label]));
  return (
    <div className="space-y-3">
      {fields.map((f: any, i: number) => {
        const label = labelMap[f.name] ?? "NOT_EVALUATED";
        return (
          <div key={i} className="flex justify-between items-start p-3 rounded border border-ink-100 bg-white">
            <div className="flex-1">
              <div className="text-sm font-medium text-ink-900">{f.name}</div>
              <div className="text-sm text-ink-700 mt-0.5 truncate max-w-[70%]">{f.value}</div>
            </div>
            <LabelBadge kind="label" value={label} size="xs" />
          </div>
        )})}
      {fields.length === 0 && (
        <div className="text-center py-8 text-sm text-ink-500">No fields extracted.</div>
      )}
    </div>
  );
}

function TokensPanel({ tokens }: any) {
  return (
    <div className="space-y-2">
      <div className="overflow-x-auto">
        <table className="w-full text-sm text-left border-collapse">
          <thead>
            <tr className="border-b border-ink-100">
              <th className="pb-2 text-[10px] font-bold text-ink-500 uppercase">Text</th>
              <th className="pb-2 text-[10px] font-bold text-ink-500 uppercase">Canonical</th>
              <th className="pb-2 text-[10px] font-bold text-ink-500 uppercase">Provenance</th>
              <th className="pb-2 text-[10px] font-bold text-ink-500 uppercase">Status</th>
              <th className="pb-2 text-[10px] font-bold text-ink-500 uppercase">Confidence</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-ink-50">
            {tokens.map((t: any, i: number) => (
              <tr key={i} className="hover:bg-ink-50">
                <td className="p-2 text-ink-700 truncate max-w-[30%]">{t.text}</td>
                <td className="p-2 font-mono text-ink-900">{t.canonical}</td>
                <td className="p-2"><LabelBadge kind="provenance" value={t.provenance} size="xs" /></td>
                <td className="p-2"><LabelBadge kind="label" value={t.status} size="xs" /></td>
                <td className="p-2 text-ink-500">{t.confidence != null ? t.confidence.toFixed(2) : "—"}</td>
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
    <div className="space-y-4">
      <div className="rounded-xl border border-ink-100 bg-white p-4">
        <h4 className="text-xs font-semibold text-ink-900 uppercase tracking-wider mb-3">Rule flags</h4>
        <div className="flex flex-wrap gap-1">
          {rule_flags.length ? (
            rule_flags.map((f: string, i: number) => (
              <span key={i} className="text-[10px] border border-rose-200 bg-rose-50 text-rose-700 px-2 py-0.5 rounded">
                {f}
              </span>
            ))
          ) : (
            <span className="text-[10px] text-ink-400 italic">None</span>
          )}
        </div>
      </div>

      <div className="rounded-xl border border-ink-100 bg-white p-4">
        <h4 className="text-xs font-semibold text-ink-900 uppercase tracking-wider mb-3">Manipulation flags (M1–M5)</h4>
        <div className="space-y-1">
          {manipulation_flags.length ? (
            manipulation_flags.map((mf: any, i: number) => (
              <div key={i} className="flex justify-between items-center p-2 rounded border border-ink-100">
                <div>
                  <div className="text-xs font-medium text-ink-900">{mf.flag_id}</div>
                  <div className="text-[10px] text-ink-500">{mf.evidence}</div>
                </div>
                <span className="text-[10px] font-bold text-rose-600">{mf.severity}</span>
              </div>
            ))
          ) : (
            <span className="text-[10px] text-ink-400 italic">None</span>
          )}
        </div>
      </div>

      <div className="rounded-xl border border-ink-100 bg-white p-4">
        <h4 className="text-xs font-semibold text-ink-900 uppercase tracking-wider mb-3">Seal &amp; ledger</h4>
        <div className="space-y-2 text-sm">
          <div className="flex justify-between">
            <span className="text-ink-500">Record root</span>
            <span className="font-mono text-[10px] text-ink-900 truncate">{shortenHash(record_root)}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-ink-500">PII ref</span>
            <span className="font-mono text-[10px] text-ink-900 truncate">{shortenHash(pii_ref)}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-ink-500">Ledger entries</span>
            <span className="font-mono text-ink-900">{conservation_ledger.length}</span>
          </div>
          {proposer && (
            <div className="flex justify-between">
              <span className="text-ink-500">Proposer</span>
              <span className="text-[10px] text-ink-900">{proposer.proposer_id ?? "—"}</span>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
