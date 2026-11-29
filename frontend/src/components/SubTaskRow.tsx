import {
  FileText, Ruler, Shield, Hash, Database, AlertTriangle, GitBranch, Scale,
  Eye, Contrast, Scan, Link, Zap, Flag, LogIn, Percent, ShieldCheck,
  ClipboardList, Layers, List, Calendar, Tag, Code, Link2, Wand, User, Share,
  Settings, Key, Save, ChevronRight, ChevronDown,
} from "lucide-react";
import type { SubTaskState } from "@/types";
import { TASK_LABELS } from "@/types";
import { formatMs, statusColor } from "@/utils/format";

interface SubTaskRowProps {
  task: string;
  state: SubTaskState;
  expanded: boolean;
  onToggle: () => void;
}

const ICONS: Record<string, React.ElementType> = {
  file_type: FileText,
  size_check: Ruler,
  safe_filename: Shield,
  sha256: Hash,
  cache_check: Database,
  malware_scan: AlertTriangle,
  version_register: GitBranch,
  text_extract: FileText,
  cheap_rules: Scale,
  font_rules: Eye,
  render_ghost: Eye,
  contrast: Contrast,
  ocr_gate: Scan,
  match_ocr: Link,
  injection_scan: Zap,
  verdict: Flag,
  pre_gate: LogIn,
  suspicion: Percent,
  file_state: ShieldCheck,
  audit_write: ClipboardList,
  sections: Layers,
  fields: List,
  date_intervals: Calendar,
  labels: Tag,
  rule_flags: Code,
  manipulation_flags: AlertTriangle,
  conservation_ledger: List,
  record_root: Link2,
  canonicalise: Wand,
  provenance_status: User,
  relations: Share,
  invariants: Settings,
  report_hash: Key,
  seal: ShieldCheck,
  cache_write: Save,
};

export function SubTaskRow({ task, state, expanded, onToggle }: SubTaskRowProps) {
  const statusColorCls = statusColor(state.status);

  const Icon = ICONS[task] || FileText;
  const output = state.output;
  const hasOutput = output != null && Object.keys(output).length > 0;

  return (
    <div className="min-w-0">
      <button
        type="button"
        onClick={onToggle}
        className={`subtask-row flex w-full min-w-0 items-center gap-2 rounded-lg border border-transparent px-2 py-2 text-left sm:gap-3 sm:px-3 ${statusColorCls}`}
        aria-expanded={expanded}
        aria-label={`${expanded ? "Collapse" : "Expand"} ${TASK_LABELS[task] ?? task}`}
      >
        {expanded ? (
          <ChevronDown className="h-4 w-4 shrink-0 text-ink-400" />
        ) : (
          <ChevronRight className="h-4 w-4 shrink-0 text-ink-400" />
        )}
        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-white/80">
          <Icon className="h-4 w-4 text-ink-500" />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-xs font-medium text-ink-900" title={TASK_LABELS[task] ?? task}>
            {TASK_LABELS[task] ?? task}
          </span>
          <span className="mt-0.5 flex flex-wrap items-center gap-2">
            <span className={`inline-flex rounded-full border px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wide ${statusColorCls}`}>
              {state.status}
            </span>
            {state.ms != null && <span className="text-[10px] text-ink-500">{formatMs(state.ms)}</span>}
          </span>
        </span>
      </button>
      {expanded && hasOutput && (
        <pre className="mx-2 mb-2 max-h-48 max-w-full overflow-auto whitespace-pre-wrap break-words rounded-lg border border-ink-800 bg-ink-900 p-3 font-mono text-[10px] text-ink-100 sm:mx-3">
          {JSON.stringify(output, null, 2)}
        </pre>
      )}
    </div>
  );
}
