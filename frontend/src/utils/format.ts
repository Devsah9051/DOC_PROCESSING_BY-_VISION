export function formatMs(ms?: number | null): string {
  if (ms == null) return "—";
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(2)} s`;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(2)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function shortenHash(hash?: string | null, len = 12): string {
  if (!hash) return "—";
  return hash.length > len ? `${hash.slice(0, len)}…` : hash;
}

export function statusColor(status: string): string {
  switch (status) {
    case "pending": return "text-ink-500 bg-ink-50 border-ink-100";
    case "running": return "text-brand-600 bg-brand-50 border-brand-200 animate-pulse";
    case "done": return "text-emerald-700 bg-emerald-50 border-emerald-100";
    case "failed": return "text-rose-700 bg-rose-50 border-rose-100";
    case "skipped": return "text-ink-400 bg-ink-100 border-ink-200";
    default: return "text-ink-500";
  }
}
