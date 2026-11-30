import { useEffect, useMemo, useState } from "react";
import { useJobStore } from "@/store/useJobStore";
import { getJobPages, pageImageUrl, type PagePreview } from "@/lib/api";
import { sectionColour } from "@/lib/explain";
import { FileImage } from "lucide-react";

interface Box {
  page: number;
  bbox: number[];
  colour: string;
  label: string;
  kind: "section" | "entry";
}

/** ADR-047: the processed pages with what was found drawn on top (sections and
 *  experience / education entries), so a reviewer can check the extraction. */
export function DocumentView() {
  const result = useJobStore((s) => s.result);
  const jobId = useJobStore((s) => s.jobId);
  const [pages, setPages] = useState<PagePreview[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [show, setShow] = useState({ section: true, entry: true });

  useEffect(() => {
    if (!jobId) return;
    let live = true;
    getJobPages(jobId)
      .then((p) => live && setPages(p))
      .catch(() => live && setError("No page preview is available for this job (refused files and older jobs have none)."));
    return () => {
      live = false;
    };
  }, [jobId]);

  const boxes = useMemo<Box[]>(() => {
    if (!result) return [];
    const out: Box[] = [];
    const all: any[] = result.sections ?? [];
    for (const s of all) {
      if (!s.bbox || s.bbox.length !== 4 || (s.level ?? 1) !== 1) continue;
      const page = s.page_start ?? 0;
      // a level-1 section with sub-sections keeps only its heading: draw the
      // union of the section and its descendants on its first page
      let [x0, y0, x1, y1] = s.bbox as number[];
      const stack = [s.section_id];
      while (stack.length) {
        const pid = stack.pop();
        for (const c of all) {
          if (pid && c.parent_id === pid) {
            stack.push(c.section_id);
            if (c.bbox?.length === 4 && (c.page_start ?? 0) === page) {
              x0 = Math.min(x0, c.bbox[0]); y0 = Math.min(y0, c.bbox[1]);
              x1 = Math.max(x1, c.bbox[2]); y1 = Math.max(y1, c.bbox[3]);
            }
          }
        }
      }
      out.push({ page, bbox: [x0, y0, x1, y1], colour: sectionColour(s.name), label: s.name, kind: "section" });
    }
    const tree = result.structure_content_tree ?? {};
    for (const [key, list] of [["experience", tree.experience ?? []], ["education", tree.education ?? []]] as const) {
      for (const e of list as any[]) {
        for (const sp of (e.spans ?? []).slice(0, 1)) {
          out.push({ page: sp.page, bbox: sp.bbox, colour: sectionColour(key), label: key === "experience"
            ? (e.role ?? e.org ?? "entry") : (e.degree ?? e.institution ?? "entry"), kind: "entry" });
        }
      }
    }
    return out;
  }, [result]);

  if (error) {
    return (
      <div className="flex items-center gap-2 rounded-xl border border-ink-100 bg-white p-4 text-sm text-ink-500">
        <FileImage className="h-4 w-4" aria-hidden="true" /> {error}
      </div>
    );
  }
  if (!pages) return <p className="text-sm text-ink-400">Loading pages…</p>;

  const legend = Array.from(new Set(boxes.filter((b) => b.kind === "section").map((b) => b.label)));

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-ink-100 bg-white p-3 text-xs">
        <label className="inline-flex items-center gap-1.5">
          <input type="checkbox" checked={show.section} onChange={(e) => setShow({ ...show, section: e.target.checked })} />
          Sections
        </label>
        <label className="inline-flex items-center gap-1.5">
          <input type="checkbox" checked={show.entry} onChange={(e) => setShow({ ...show, entry: e.target.checked })} />
          Entries
        </label>
        <span className="mx-1 h-4 w-px bg-ink-200" aria-hidden="true" />
        {legend.map((l) => (
          <span key={l} className="inline-flex items-center gap-1 text-ink-600">
            <span className="h-2.5 w-2.5 rounded-sm" style={{ background: sectionColour(l) }} aria-hidden="true" />
            {l}
          </span>
        ))}
      </div>
      {pages.map((pg) => (
        <figure key={pg.page} className="overflow-hidden rounded-xl border border-ink-200 bg-white shadow-sm">
          <div className="relative w-full">
            <img src={pageImageUrl(jobId!, pg.page)} alt={`Page ${pg.page + 1}`} className="block h-auto w-full" />
            <svg viewBox={`0 0 ${pg.width_pt} ${pg.height_pt}`} className="absolute inset-0 h-full w-full" aria-hidden="true">
              {boxes
                .filter((b) => b.page === pg.page && show[b.kind])
                .map((b, i) => {
                  const [x0, y0, x1, y1] = b.bbox;
                  const pad = b.kind === "section" ? 3 : 1;
                  return (
                    <g key={i}>
                      <rect x={x0 - pad} y={y0 - pad} width={Math.max(2, x1 - x0 + 2 * pad)} height={Math.max(2, y1 - y0 + 2 * pad)}
                        fill={b.kind === "section" ? b.colour + "14" : b.colour + "26"} stroke={b.colour}
                        strokeWidth={b.kind === "section" ? 1.4 : 0.8} strokeDasharray={b.kind === "entry" ? "3 2" : undefined} rx={2} />
                      {b.kind === "section" && (
                        <text x={x0 - pad + 2} y={y0 - pad - 2} fontSize={Math.max(6, pg.width_pt / 70)} fill={b.colour} fontWeight={600}>
                          {b.label}
                        </text>
                      )}
                    </g>
                  );
                })}
            </svg>
          </div>
          <figcaption className="border-t border-ink-100 px-3 py-1.5 text-[11px] text-ink-500">Page {pg.page + 1}</figcaption>
        </figure>
      ))}
    </div>
  );
}
