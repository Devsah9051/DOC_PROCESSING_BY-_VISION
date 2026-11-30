import { useMemo, useState } from "react";

/** ADR-043 C8: sections as a tree (level-1 → level-2 sub-sections) with the
 *  section-record fields, and the section's sealed blocks highlighted on a
 *  page sketch. Works with 1.0–1.3 outputs too (flat list, no blocks). */

const PAGE_W = 612;
const PAGE_H = 792;

export interface SectionRecord {
  name?: string;
  text?: string;
  word_ids?: string[];
  bbox?: number[];
  start_line?: number;
  end_line?: number;
  line_class?: string;
  section_id?: string;
  heading?: string;
  level?: number;
  parent_id?: string;
  page_start?: number;
  page_end?: number;
  block_ids?: string[];
  detection_method?: string;
  confidence?: number;
  validation_status?: string;
}

export interface BlockRecord {
  block_id: string;
  page: number;
  type: string;
  text: string;
  bbox: number[];
  reading_order?: number;
}

const BLOCK_STYLE: Record<string, string> = {
  heading: "fill-brand-300/60 stroke-brand-700",
  list: "fill-emerald-200/60 stroke-emerald-600",
  furniture: "fill-ink-200/60 stroke-ink-500",
  glyph: "fill-ink-200/60 stroke-ink-500",
  body: "fill-amber-200/60 stroke-amber-600",
};

function BlockSketch({ blocks }: { blocks: BlockRecord[] }) {
  if (!blocks.length) {
    return <p className="mt-2 text-xs italic text-ink-400">No block records for this section (output older than 1.4.0).</p>;
  }
  const pages = Array.from(new Set(blocks.map((b) => b.page))).sort((a, b) => a - b);
  return (
    <div className="mt-3 flex flex-wrap gap-3">
      {pages.map((pg) => {
        const bs = blocks.filter((b) => b.page === pg);
        const w = Math.max(PAGE_W, ...bs.map((b) => b.bbox[2] + 10));
        const h = Math.max(PAGE_H, ...bs.map((b) => b.bbox[3] + 10));
        return (
          <figure key={pg} className="text-center">
            <svg viewBox={`0 0 ${w} ${h}`} className="h-48 w-auto rounded border border-ink-200 bg-white" role="img"
              aria-label={`page ${pg + 1}: ${bs.length} blocks`}>
              {bs.map((b) => (
                <rect key={b.block_id} x={b.bbox[0]} y={b.bbox[1]} width={Math.max(2, b.bbox[2] - b.bbox[0])}
                  height={Math.max(2, b.bbox[3] - b.bbox[1])} strokeWidth={2}
                  className={BLOCK_STYLE[b.type] ?? BLOCK_STYLE.body}>
                  <title>{`${b.type}: ${b.text.slice(0, 80)}`}</title>
                </rect>
              ))}
            </svg>
            <figcaption className="mt-1 font-mono text-[10px] text-ink-500">p.{pg + 1} · {bs.length} blocks</figcaption>
          </figure>
        );
      })}
    </div>
  );
}

function Meta({ label, value }: { label: string; value?: string | number | null }) {
  return (
    <div className="min-w-0">
      <div className="text-[10px] font-medium uppercase tracking-wide text-ink-400">{label}</div>
      <div className="mt-0.5 break-words text-xs font-medium text-ink-700">{value ?? "—"}</div>
    </div>
  );
}

function SectionCard({ s, kids, blocksById, depth }: {
  s: SectionRecord; kids: SectionRecord[]; blocksById: Map<string, BlockRecord>; depth: number;
}) {
  const [open, setOpen] = useState(false);
  const blocks = (s.block_ids ?? []).map((id) => blocksById.get(id)).filter(Boolean) as BlockRecord[];
  const pages = s.page_start != null
    ? (s.page_end != null && s.page_end !== s.page_start ? `${s.page_start + 1}–${s.page_end + 1}` : `${s.page_start + 1}`)
    : null;
  return (
    <article className={"min-w-0 rounded-xl border p-3 sm:p-4 " +
      (depth ? "border-ink-100 bg-white" : "border-ink-100 bg-ink-50/40")}>
      <button type="button" onClick={() => setOpen((o) => !o)} className="flex w-full min-w-0 flex-wrap items-start gap-2 text-left"
        title="Show the section's blocks on the page">
        <h5 className="min-w-0 flex-1 break-words text-sm font-semibold text-ink-900">
          {s.heading && s.heading.replace(/\n/g, " ") !== s.name ? (
            <>{s.heading.replace(/\n/g, " ")} <span className="font-normal text-ink-500">→ {s.name}</span></>
          ) : (s.name || "Section")}
        </h5>
        {s.level === 2 && (
          <span className="rounded-full border border-ink-200 bg-white px-2 py-0.5 text-[10px] text-ink-600">sub-section</span>
        )}
        {s.detection_method && (
          <span className="rounded-full border border-brand-100 bg-brand-50 px-2 py-0.5 text-[10px] font-medium text-brand-700">
            {s.detection_method}
          </span>
        )}
        {s.validation_status && (
          <span className={"rounded-full px-2 py-0.5 text-[10px] font-medium " +
            (s.validation_status === "validated" ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200" : "bg-ink-100 text-ink-600")}>
            {s.validation_status}
          </span>
        )}
      </button>
      <p className="mt-3 whitespace-pre-wrap break-words text-sm leading-6 text-ink-700">{s.text || "No section text available."}</p>
      <div className="mt-4 grid min-w-0 grid-cols-2 gap-2 border-t border-ink-100 pt-3 sm:grid-cols-4">
        <Meta label="Words" value={s.word_ids?.length ?? 0} />
        <Meta label="Pages" value={pages} />
        <Meta label="Blocks" value={s.block_ids?.length ?? null} />
        <Meta label="Confidence" value={s.confidence != null ? s.confidence.toFixed(2) : null} />
      </div>
      {open && <BlockSketch blocks={blocks} />}
      {kids.length > 0 && (
        <div className="mt-3 grid gap-2 border-l-2 border-brand-100 pl-3">
          {kids.map((k, i) => (
            <SectionCard key={k.section_id ?? i} s={k} kids={[]} blocksById={blocksById} depth={depth + 1} />
          ))}
        </div>
      )}
    </article>
  );
}

export function SectionTree({ sections, blocks }: { sections: SectionRecord[]; blocks?: BlockRecord[] | null }) {
  const blocksById = useMemo(() => new Map((blocks ?? []).map((b) => [b.block_id, b])), [blocks]);
  const { roots, children } = useMemo(() => {
    const ids = new Set(sections.map((s) => s.section_id).filter(Boolean));
    const children = new Map<string, SectionRecord[]>();
    const roots: SectionRecord[] = [];
    for (const s of sections) {
      if (s.parent_id && ids.has(s.parent_id)) {
        children.set(s.parent_id, [...(children.get(s.parent_id) ?? []), s]);
      } else {
        roots.push(s);
      }
    }
    return { roots, children };
  }, [sections]);
  return (
    <div className="grid min-w-0 gap-3 p-3 sm:p-4">
      {blocks?.length ? (
        <p className="text-xs text-ink-500">Click a section heading to highlight its blocks on the page.</p>
      ) : null}
      {roots.map((s, i) => (
        <SectionCard key={s.section_id ?? i} s={s} kids={(s.section_id && children.get(s.section_id)) || []}
          blocksById={blocksById} depth={0} />
      ))}
    </div>
  );
}
