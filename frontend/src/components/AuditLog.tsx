import { ShieldCheck, ShieldAlert, Link, Clock, FileJson } from "lucide-react";

interface AuditEntry {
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
    <div className="glass-panel p-5">
      <div className="flex items-center justify-between mb-4">
        <div>
          <h3 className="text-sm font-semibold text-ink-900">Audit Log</h3>
          <p className="text-xs text-ink-500">Append-only, hash-chained log entries</p>
        </div>
        <div className={`flex items-center gap-2 ${chainVerified ? "text-emerald-700" : "text-rose-700"}`}>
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
            <div key={entry.entry_hash ?? i} className="rounded-lg border border-ink-100 bg-white/50 p-3">
              <div className="flex items-center justify-between mb-1">
                <span className="text-[10px] font-bold uppercase tracking-wider text-ink-500">
                  {entry.kind ?? "entry"}
                </span>
                <span className="text-[10px] text-ink-400 font-mono">
                  {new Date(entry.created_at ?? "").toLocaleString()}
                </span>
              </div>
              <div className="flex items-center gap-2 mb-2">
                <span className="text-[10px] text-ink-500 truncate max-w-[45%]" title={entry.version_id ?? "—"}>
                  v:{entry.version_id ?? "—"}
                </span>
                <button
                  onClick={() => navigator.clipboard.writeText(entry.entry_hash ?? "")}
                  className="p-1 text-ink-400 hover:text-ink-600"
                  title="Copy entry hash"
                >
                  <Link className="w-3 h-3" />
                </button>
              </div>
              {entry.payload && (
                <div className="text-[10px] text-ink-600 bg-ink-50 rounded p-2 overflow-x-auto font-mono break-all">
                  {JSON.stringify(entry.payload, null, 2)}
                </div>
              )}
              <div className="flex items-center gap-2 mt-2">
                <span className="text-[10px] text-ink-500">hash:</span>
                <span className="text-[10px] font-mono text-ink-700 truncate max-w-[60%]">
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
    <div className="glass-panel p-3">
      <div className="flex items-center justify-between mb-2">
        <h3 className="text-xs font-semibold text-ink-900 uppercase tracking-wider">Raw JSON</h3>
        <button
          onClick={() => navigator.clipboard.writeText(JSON.stringify(result, null, 2))}
          className="p-1 text-ink-400 hover:text-ink-600"
          title="Copy JSON"
        >
          <FileJson className="w-3 h-3" />
        </button>
      </div>
      <div className="bg-ink-900 rounded p-3 overflow-x-auto font-mono text-[10px] text-ink-100 max-h-[60vh]">
        {JSON.stringify(result, null, 2)}
      </div>
    </div>
  );
}
