import { Info } from "lucide-react";
import type { Provenance, FieldLabel, TokenStatus } from "@/utils/labels";
import { PROVENANCE_STYLE, LABEL_STYLE, STATUS_STYLE } from "@/utils/labels";

interface LabelBadgeProps {
  kind: "provenance" | "label" | "status";
  value: string;
  size?: "sm" | "xs";
}

export function LabelBadge({ kind, value, size = "sm" }: LabelBadgeProps) {
  const isProvenance = kind === "provenance";
  const pStyle = PROVENANCE_STYLE[value as Provenance];
  const lStyle = LABEL_STYLE[value as FieldLabel];
  const statusStyle = STATUS_STYLE[value as TokenStatus];
  const style = isProvenance ? pStyle : kind === "status" ? statusStyle : lStyle;
  const fallback = isProvenance ? PROVENANCE_STYLE.INFERRED : LABEL_STYLE.NOT_EVALUATED;
  const s = style || fallback;

  const base = `inline-flex max-w-full items-center gap-1.5 whitespace-normal break-words rounded-md border px-2 py-0.5 text-xs font-medium ${s.border} ${s.bg} ${s.text}`;
  const sizeCls = size === "xs" ? "px-1.5 py-0" : "";

  return (
    <span className={`${base} ${sizeCls}`}>
      <span className={`w-1.5 h-1.5 rounded-full ${s.dot}`} />
      {isProvenance ? (
        <>
          {value}
          {value === "INFERRED" && (
            <span className="ml-0.5" title="Inferred information — not directly stated in source">
              <Info className="w-2.5 h-2.5" />
            </span>
          )}
        </>
      ) : (
        value
      )}
    </span>
  );
}
