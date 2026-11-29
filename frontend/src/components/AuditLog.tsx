import { ShieldCheck, ShieldAlert, Link, Clock, FileJson } from "lucide-react";

export interface AuditEntry {
  entry_hash?: string;
  prev_hash?: string;
  kind?: string;
  version_id?: string | null;
  payload?: any;
  created_at?: string | null;
  signature?: string | null;
}

interface AuditLogProps {
  entries: AuditEntry[];
  chainVerified: boolean;
}

export function AuditLog({ entries, chainVerified }: AuditLogProps) {
  const sorted = [...entries].reverse(); // oldest first for display

  return (
    <div className="glass-panel min-w-0 p-4 shadow-sm sm:p-5">
      <div className="mb-4 flex min-w-0 flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold text-ink-900">Audit Log</h3>
          <p className="break-words text-xs text-ink-500">Append-only, hash-chained log entries</p>
        </div>
        <div className={`inline-flex w-fit shrink-0 items-center gap-2 rounded-full px-2.5 py-1 ${chainVerified ? "bg-emerald-50 text-emerald-700" : "bg-rose-50 text-rose-700"}`}>
          {chainVerified ? (
            <>
              <ShieldCheck className="w-4 h-4" />
              <span className="text-xs font-medium">Chain verified ✓</span>
            </>
          ) : (
            <>
              <ShieldAlert className="w-4 h-4" />
              <span className="text-xs font-medium">Chain unverified</span>
            </>
          )}
        </div>
      </div>

      {sorted.length === 0 ? (
        <div className="text-center py-8">
          <Clock className="w-8 h-8 text-ink-300 mx-auto mb-2" />
          <p className="text-sm text-ink-500">No audit entries yet.</p>
        </div>
      ) : (
        <div className="space-y-3">
          {sorted.map((entry, i) => (
            <div key={entry.entry_hash ?? i} className="min-w-0 rounded-xl border border-ink-100 bg-white p-3">
              <div className="mb-2 flex min-w-0 flex-wrap items-center justify-between gap-2">
                <span className="text-[10px] font-bold uppercase tracking-wider text-ink-500">
                  {entry.kind ?? "entry"}
                </span>
                <span className="break-words text-[10px] font-mono text-ink-400">
                  {new Date(entry.created_at ?? "").toLocaleString()}
                </span>
              </div>
              <div className="mb-2 flex min-w-0 items-center gap-2">
                <span className="min-w-0 break-all text-[10px] text-ink-500" title={entry.version_id ?? "—"}>
                  v:{entry.version_id ?? "—"}
                </span>
                <button
                  type="button"
                  onClick={() => navigator.clipboard.writeText(entry.entry_hash ?? "")}
                  className="shrink-0 rounded-md p-1 text-ink-400 hover:bg-ink-50 hover:text-ink-600"
                  title="Copy entry hash"
                  aria-label="Copy entry hash"
                >
                  <Link className="w-3 h-3" />
                </button>
              </div>
              {entry.payload && (
                <pre className="max-w-full overflow-auto whitespace-pre-wrap break-words rounded-lg bg-ink-50 p-2 font-mono text-[10px] text-ink-600">
                  {JSON.stringify(entry.payload, null, 2)}
                </pre>
              )}
              <div className="mt-2 grid min-w-0 grid-cols-[auto_minmax(0,1fr)] items-start gap-2">
                <span className="text-[10px] text-ink-500">hash:</span>
                <span className="break-all font-mono text-[10px] text-ink-700">
                  {entry.entry_hash ?? "—"}
                </span>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function RawJson({ result }: { result: any }) {
  return (
    <div className="glass-panel min-w-0 p-3 shadow-sm sm:p-4">
      <div className="mb-2 flex items-center justify-between gap-3">
        <h3 className="text-xs font-semibold text-ink-900 uppercase tracking-wider">Raw JSON</h3>
        <button
          type="button"
          onClick={() => navigator.clipboard.writeText(JSON.stringify(result, null, 2))}
          className="shrink-0 rounded-md p-1 text-ink-400 hover:bg-ink-50 hover:text-ink-600"
          title="Copy JSON"
          aria-label="Copy raw JSON"
        >
          <FileJson className="w-3 h-3" />
        </button>
      </div>
      <pre className="max-h-[60vh] max-w-full overflow-auto whitespace-pre-wrap break-words rounded-lg bg-ink-900 p-3 font-mono text-[10px] leading-5 text-ink-100">
        {JSON.stringify(result, null, 2)}
      </pre>
    </div>
  );
}
