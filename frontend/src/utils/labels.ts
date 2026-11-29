export type Provenance = "STATED" | "NORMALIZED" | "PROPOSED_AGREED" | "INFERRED";
export type FieldStatus = "PRESENT" | "UNMAPPED" | "NOT_ACCEPTED" | "MISSING";
export type FieldLabel = "FACT" | "CONFLICT" | "CONTRADICTION" | "NOT_EVALUATED";
export type TokenStatus = FieldStatus;

export const PROVENANCE_STYLE: Record<Provenance, { bg: string; border: string; text: string; dot: string }> = {
  STATED: { bg: "bg-emerald-50", border: "border-emerald-200", text: "text-emerald-700", dot: "bg-emerald-500" },
  NORMALIZED: { bg: "bg-amber-50", border: "border-amber-200", text: "text-amber-700", dot: "bg-amber-500" },
  PROPOSED_AGREED: { bg: "bg-blue-50", border: "border-blue-200", text: "text-blue-700", dot: "bg-blue-500" },
  INFERRED: { bg: "bg-purple-50", border: "border-purple-200 dotted", text: "text-purple-700", dot: "bg-purple-500" },
};

export const LABEL_STYLE: Record<FieldLabel, { bg: string; border: string; text: string; dot: string }> = {
  FACT: { bg: "bg-emerald-50", border: "border-emerald-200", text: "text-emerald-700", dot: "bg-emerald-500" },
  CONFLICT: { bg: "bg-amber-50", border: "border-amber-200", text: "text-amber-700", dot: "bg-amber-500" },
  CONTRADICTION: { bg: "bg-rose-50", border: "border-rose-200", text: "text-rose-700", dot: "bg-rose-500" },
  NOT_EVALUATED: { bg: "bg-ink-50", border: "border-ink-200", text: "text-ink-700", dot: "bg-ink-500" },
};

export const STATUS_STYLE: Record<TokenStatus, { bg: string; border: string; text: string; dot: string }> = {
  PRESENT: { bg: "bg-emerald-50", border: "border-emerald-200", text: "text-emerald-700", dot: "bg-emerald-500" },
  UNMAPPED: { bg: "bg-ink-50", border: "border-ink-200", text: "text-ink-700", dot: "bg-ink-500" },
  NOT_ACCEPTED: { bg: "bg-rose-50", border: "border-rose-200", text: "text-rose-700", dot: "bg-rose-500" },
  MISSING: { bg: "bg-amber-50", border: "border-amber-200", text: "text-amber-700", dot: "bg-amber-500" },
};

export function provenanceLabel(p?: string | null): Provenance {
  return (p ?? "INFERRED") as Provenance;
}
