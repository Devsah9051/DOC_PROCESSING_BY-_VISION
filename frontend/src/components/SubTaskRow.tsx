import {
  FileText, Ruler, Shield, Hash, Database, AlertTriangle, GitBranch, Scale,
  Eye, Contrast, Scan, Link, Zap, Flag, LogIn, Percent, ShieldCheck,
  ClipboardList, Layers, List, Calendar, Tag, Code, Link2, Wand, User, Share,
  Settings,   Key, Save, ChevronRight, ChevronDown, Archive,
} from "lucide-react";import type { SubTaskState } from "@/types";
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
  const hasOutput = output && Object.keys(output).length > 0;

  return (
    <div className={`subtask-row flex items-center gap-3 px-3 py-2.5 rounded-lg border border-transparent ${statusColorCls}`}>
      <button onClick={onToggle} className="p-1 text-ink-400 hover:text-ink-600">
        {expanded ? <ChevronDown className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
      </button>
      <div className="w-8 flex-shrink-0">
        <Icon className="text-ink-400" />
      </div>
      <div className="flex-1 min-w-0">
        <div className="text-xs font-medium text-ink-900 truncate" title={TASK_LABELS[task] ?? task}>
          {TASK_LABELS[task] ?? task}
        </div>
        <div className="flex items-center gap-2">
          <span className={`text-[10px] font-bold uppercase tracking-wider ${statusColorCls}`}>
            {state.status}
          </span>
          {state.ms != null && <span className="text-[10px] text-ink-400">{formatMs(state.ms)}</span>}
        </div>
      </div>
      <div className="flex items-center gap-1">
        {expanded && hasOutput && (
          <button className="p-1.5 text-ink-400 hover:text-ink-600" title="View output">
            <Archive className="w-3 h-3" />
          </button>
        )}
      </div>
    </div>
  );
}
