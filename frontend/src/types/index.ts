export type JobPhase = "idle" | "processing" | "complete" | "error";

export interface SubTaskEvent {
  job_id: string;
  stage: string;
  task: string;
  status: "pending" | "running" | "done" | "failed" | "skipped";
  started_at?: number | null;
  ended_at?: number | null;
  ms?: number | null;
  output?: any;
}

export interface SubTaskState {
  status: "pending" | "running" | "done" | "failed" | "skipped";
  ms?: number | null;
  output?: any;
  started_at?: number | null;
  ended_at?: number | null;
}

export interface StageState {
  name: string;
  label: string;
  tasks: Record<string, SubTaskState>;
}

export interface FileCardState {
  filename: string;
  content_type: string;
  size: number;
  sha256: string;
  progress: number; // 0-100
}

export interface JobResult {
  status: string;
  error?: string;
  sections?: any[];
  tokens?: any[];
  verdict?: any;
  file_state?: any;
  versions?: any;
  timings_ms?: any;
  prev_hash?: string;
  report_hash?: string;
  signature?: string;
  clean_artifact_sha256?: string | null;
  raw_sha256?: string | null;
  sanitized_sha256?: string | null;
  structure_record_root?: string | null;
  structure_pii_ref?: string | null;
  structure_labels?: any[];
  structure_rule_flags?: string[];
  structure_manipulation_flags?: any[];
  structure_date_intervals?: any[];
  structure_conservation_ledger?: any[];
  structure_track?: string | null;
  structure_proposer?: any;
  taxonomy_version?: string | null;
  negative_pairs_applied?: any[];
  unmapped_rate?: number | null;
  invariants?: any;
  fields?: any[];
}

export interface JobStore {
  phase: JobPhase;
  jobId: string | null;
  uploadId: string | null;
  fileCard: FileCardState | null;
  stages: Record<string, StageState>;
  result: JobResult | null;
  error: string | null;
  connected: boolean;
  setPhase: (phase: JobPhase) => void;
  setJob: (jobId: string, uploadId: string, fileCard: FileCardState) => void;
  applyEvent: (event: SubTaskEvent) => void;
  setResult: (result: JobResult) => void;
  setError: (error: string) => void;
  setConnected: (connected: boolean) => void;
  reset: () => void;
  progress: () => number;
}

export const STAGE_ORDER: string[] = ["intake", "verify", "govern", "structure", "normalise"];

export const STAGE_SUBTASKS: Record<string, string[]> = {
  intake: ["file_type", "size_check", "safe_filename", "sha256", "cache_check", "malware_scan", "version_register"],
  verify: ["text_extract", "cheap_rules", "font_rules", "render_ghost", "contrast", "ocr_gate", "match_ocr", "injection_scan", "verdict"],
  govern: ["pre_gate", "suspicion", "file_state", "audit_write"],
  structure: ["sections", "fields", "date_intervals", "labels", "rule_flags", "manipulation_flags", "conservation_ledger", "record_root"],
  normalise: ["canonicalise", "provenance_status", "relations", "invariants", "report_hash", "seal", "cache_write"],
};

export const STAGE_LABELS: Record<string, string> = {
  intake: "Intake",
  verify: "Verify",
  govern: "Govern",
  structure: "Structure",
  normalise: "Normalise",
};

export const TASK_LABELS: Record<string, string> = {
  file_type: "File type",
  size_check: "Size check",
  safe_filename: "Sanitize filename",
  sha256: "SHA-256",
  cache_check: "Cache check",
  malware_scan: "Malware scan",
  version_register: "Version register",
  text_extract: "Text extract",
  cheap_rules: "Cheap rules",
  font_rules: "Font rules",
  render_ghost: "Render ghost",
  contrast: "Contrast",
  ocr_gate: "OCR gate",
  match_ocr: "Match OCR",
  injection_scan: "Injection scan",
  verdict: "Verdict",
  pre_gate: "Pre gate",
  suspicion: "Suspicion",
  file_state: "File state",
  audit_write: "Audit write",
  sections: "Sections",
  fields: "Fields",
  date_intervals: "Date intervals",
  labels: "Labels",
  rule_flags: "Rule flags",
  manipulation_flags: "Manipulation flags",
  conservation_ledger: "Conservation ledger",
  record_root: "Record root",
  canonicalise: "Canonicalise",
  provenance_status: "Provenance/status",
  relations: "Relations",
  invariants: "Invariants",
  report_hash: "Report hash",
  seal: "Seal",
  cache_write: "Cache write",
};
