import { useState } from "react";
import type { ContentTree as ContentTreeData, EntryAttestation, SourceRef, SourceSpan } from "@/types";

const PAGE_W = 612;
const PAGE_H = 792;

/** Page sketch with the source bboxes highlighted (one sketch per page). */
function SourceHighlight({ spans }: { spans?: SourceSpan[] }) {
  if (!spans?.length) return <p className="mt-2 text-xs italic text-ink-400">No source location recorded.</p>;
  return (
    <div className="mt-2 flex flex-wrap gap-2">
      {spans.map((s, i) => {
        const [x0, y0, x1, y1] = s.bbox;
        const w = Math.max(PAGE_W, x1 + 10);
        const h = Math.max(PAGE_H, y1 + 10);
        return (
          <figure key={i} className="text-center">
            <svg
              viewBox={"0 0 " + w + " " + h}
              className="h-28 w-auto rounded border border-ink-200 bg-white"
              role="img"
              aria-label={"page " + (s.page + 1) + ", bbox " + s.bbox.join(", ")}
            >
              <rect
                x={x0}
                y={y0}
                width={Math.max(2, x1 - x0)}
                height={Math.max(2, y1 - y0)}
                className="fill-amber-300/60 stroke-amber-600"
                strokeWidth={3}
              />
            </svg>
            <figcaption className="mt-1 font-mono text-[10px] text-ink-500">
              p.{s.page + 1} [{s.bbox.map((v) => Math.round(v)).join(", ")}]
            </figcaption>
          </figure>
        );
      })}
    </div>
  );
}

function ProvBadge({ value }: { value?: string }) {
  if (!value) return null;
  const stated = value === "STATED";
  return (
    <span
      title={stated ? "Copied verbatim from a line of the document" : "Computed or paired (e.g. duration, date bound to a header)"}
      className={
        "rounded px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wide " +
        (stated ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200" : "bg-amber-50 text-amber-700 ring-1 ring-amber-200")
      }
    >
      {value}
    </span>
  );
}

/** Completeness, confidence and per-field provenance for one typed entry. */
function Attestation({ entry, open }: { entry: EntryAttestation; open: boolean }) {
  if (!entry.field_provenance && entry.confidence == null) return null;
  return (
    <div className="mt-2 space-y-2">
      <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
        {entry.completeness && (
          <span
            className={
              "rounded px-1.5 py-0.5 font-semibold " +
              (entry.completeness === "COMPLETE" ? "bg-brand-50 text-brand-700" : "bg-ink-100 text-ink-600")
            }
          >
            {entry.completeness}
          </span>
        )}
        {entry.confidence != null && (
          <span
            className="rounded bg-ink-100 px-1.5 py-0.5 text-ink-700"
            title="Heuristic score in [0,1] (confidence model v1), not a probability"
          >
            confidence {entry.confidence.toFixed(2)}
          </span>
        )}
        {entry.page != null && <span className="text-ink-500">p.{entry.page + 1}</span>}
      </div>
      {open && (
        <>
          <div className="flex flex-wrap gap-x-3 gap-y-1">
            {Object.entries(entry.field_provenance ?? {}).map(([f, v]) => (
              <span key={f} className="flex items-center gap-1 text-[11px] text-ink-600">
                {f} <ProvBadge value={v} />
              </span>
            ))}
          </div>
          <SourceHighlight spans={entry.spans} />
        </>
      )}
    </div>
  );
}

/** Clickable entry card: hover/click reveals provenance + highlighted source. */
function EntryCard({ entry, children }: { entry: EntryAttestation; children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <article
      onClick={() => setOpen((o) => !o)}
      title="Click to show provenance and source location"
      className={
        "min-w-0 cursor-pointer rounded-xl border p-3 transition-colors " +
        (open ? "border-amber-300 bg-amber-50/30" : "border-ink-100 bg-ink-50/40 hover:border-amber-200")
      }
    >
      {children}
      <Attestation entry={entry} open={open} />
    </article>
  );
}

function RefChips({ items, refs }: { items?: string[]; refs?: SourceRef[] }) {
  const [sel, setSel] = useState<number | null>(null);
  if (!items?.length) return null;
  return (
    <div>
      <div className="mt-2 flex flex-wrap gap-1">
        {items.map((t, i) => (
          <button
            key={i}
            type="button"
            onClick={() => setSel(sel === i ? null : i)}
            className={
              "max-w-full break-words rounded-md border px-2 py-0.5 text-[10px] " +
              (sel === i ? "border-amber-400 bg-amber-50 text-amber-800" : "border-brand-100 bg-brand-50 text-brand-700")
            }
          >
            {t}
          </button>
        ))}
      </div>
      {sel != null && refs?.[sel] && (
        <div className="mt-1 flex items-center gap-2">
          <ProvBadge value={refs[sel].provenance} />
          <SourceHighlight spans={refs[sel].spans} />
        </div>
      )}
    </div>
  );
}

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="text-sm italic text-ink-400">{children}</p>;
}

function Card({ title, count, children }: { title: string; count?: number; children: React.ReactNode }) {
  return (
    <section className="min-w-0 overflow-hidden rounded-2xl border border-ink-100 bg-white shadow-sm">
      <header className="flex items-center justify-between gap-3 border-b border-ink-100 px-4 py-3 sm:px-5">
        <h4 className="text-sm font-semibold text-ink-900">{title}</h4>
        {count != null && <span className="shrink-0 text-xs text-ink-500">{count}</span>}
      </header>
      <div className="min-w-0 p-3 sm:p-4">{children}</div>
    </section>
  );
}

function Row({ label, value }: { label: string; value?: string | null }) {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)] gap-3 text-sm">
      <span className="text-ink-500">{label}</span>
      <span className="break-words text-right text-ink-900">{value || "—"}</span>
    </div>
  );
}

function dateRange(start?: string | null, end?: string | null, isPresent?: boolean) {
  if (!start && !end && !isPresent) return null;
  return `${start ?? "?"} → ${isPresent ? "Present" : end ?? "?"}`;
}

function BulletList({ items }: { items?: string[] }) {
  if (!items?.length) return null;
  return (
    <ul className="mt-2 list-inside list-disc space-y-1 text-sm text-ink-700">
      {items.map((w, i) => (
        <li key={i} className="break-words">{w}</li>
      ))}
    </ul>
  );
}

function Chips({ items }: { items?: string[] }) {
  if (!items?.length) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-1">
      {items.map((t, i) => (
        <span key={i} className="max-w-full break-words rounded-md border border-brand-100 bg-brand-50 px-2 py-0.5 text-[10px] text-brand-700">
          {t}
        </span>
      ))}
    </div>
  );
}

export function ContentTreeView({ tree }: { tree?: ContentTreeData | null }) {
  if (!tree) {
    return (
      <div className="rounded-xl border border-dashed border-ink-200 px-4 py-10 text-center text-sm text-ink-500">
        No content tree for this result. It is produced when <code className="font-mono">structure_content_tree_enabled</code> is on
        and the document reaches Stage 4.
      </div>
    );
  }

  const p = tree.personal ?? {};
  const skills = tree.skills ?? [];
  const experience = tree.experience ?? [];
  const projects = tree.projects ?? [];
  const education = tree.education ?? [];
  const certifications = tree.certifications ?? [];

  return (
    <div className="min-w-0 space-y-5">
      {tree.confidence_model && (
        <p className="text-xs text-ink-500">
          Click an entry or a chip to see per-field provenance (STATED / DERIVED) and its source location.
          Confidence model <span className="font-mono">{tree.confidence_model}</span>: heuristic score, not a probability.
        </p>
      )}
      <Card title="Personal">
        <div className="space-y-2">
          <Row label="Name" value={p.name} />
          <Row label="Title" value={p.title} />
          <Row label="Email" value={p.email} />
          <Row label="Phone" value={p.phone} />
          <Row label="Location" value={p.location} />
          {p.field_refs && Object.keys(p.field_refs).length ? (
            <div className="flex flex-wrap gap-x-3 gap-y-1 pt-1">
              {Object.entries(p.field_refs).map(([f, r]) => (
                <span key={f} className="flex items-center gap-1 text-[11px] text-ink-600">
                  {f} <ProvBadge value={r.provenance} />
                  {r.spans?.[0] ? <span className="font-mono text-[10px] text-ink-400">p.{r.spans[0].page + 1}</span> : null}
                </span>
              ))}
            </div>
          ) : null}
          {p.links?.length ? <RefChips items={p.links} refs={p.link_refs} /> : null}
        </div>
      </Card>

      <Card title="Skills" count={skills.reduce((n, c) => n + (c.items?.length ?? 0), 0)}>
        {skills.length ? (
          <div className="space-y-3">
            {skills.map((c, i) => (
              <div key={i} className="min-w-0">
                <div className="text-xs font-semibold uppercase tracking-wide text-ink-500">{c.category}</div>
                <RefChips items={c.items} refs={c.item_refs} />
              </div>
            ))}
          </div>
        ) : (
          <Empty>No skills found.</Empty>
        )}
      </Card>

      <Card title="Experience" count={experience.length}>
        {experience.length ? (
          <div className="grid gap-3">
            {experience.map((e, i) => (
              <EntryCard key={i} entry={e}>
                <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-2">
                  <h5 className="min-w-0 break-words text-sm font-semibold text-ink-900">
                    {[e.role, e.org].filter(Boolean).join(" · ") || "Entry"}
                  </h5>
                  <span className="text-xs text-ink-500">
                    {dateRange(e.start, e.end, e.is_present)}
                    {e.duration ? " · " + e.duration : ""}
                  </span>
                </div>
                <Chips items={e.technologies} />
                <BulletList items={e.work} />
                <BulletList items={e.achievements} />
              </EntryCard>
            ))}
          </div>
        ) : (
          <Empty>No experience entries found.</Empty>
        )}
      </Card>

      <Card title="Projects" count={projects.length}>
        {projects.length ? (
          <div className="grid gap-3">
            {projects.map((pr, i) => (
              <EntryCard key={i} entry={pr}>
                <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-2">
                  <h5 className="min-w-0 break-words text-sm font-semibold text-ink-900">{pr.name || "Project"}</h5>
                  <span className="text-xs text-ink-500">{dateRange(pr.start, pr.end, pr.is_present)}</span>
                </div>
                {pr.role && <div className="mt-1 text-xs text-ink-500">{pr.role}</div>}
                <Chips items={pr.technologies} />
                <BulletList items={pr.work} />
                <BulletList items={pr.achievements} />
              </EntryCard>
            ))}
          </div>
        ) : (
          <Empty>No projects found.</Empty>
        )}
      </Card>

      <Card title="Education" count={education.length}>
        {education.length ? (
          <div className="grid gap-2">
            {education.map((ed, i) => (
              <EntryCard key={i} entry={ed}>
                <div className="text-sm">
                  <div className="break-words font-medium text-ink-900">{ed.institution || "—"}</div>
                  <div className="break-words text-ink-600">{[ed.degree, ed.field].filter(Boolean).join(", ")}</div>
                  <div className="text-xs text-ink-500">
                    {dateRange(ed.start, ed.end)} {ed.score ? "· " + ed.score : ""}
                  </div>
                </div>
              </EntryCard>
            ))}
          </div>
        ) : (
          <Empty>No education entries found.</Empty>
        )}
      </Card>

      <Card title="Certifications" count={certifications.length}>
        {certifications.length ? (
          <div className="grid gap-2">
            {certifications.map((c, i) => (
              <EntryCard key={i} entry={c}>
                <div className="text-sm">
                  <div className="break-words font-medium text-ink-900">{c.name || "—"}</div>
                  <div className="break-words text-xs text-ink-500">
                    {[c.issuer, c.date].filter(Boolean).join(" · ")}
                  </div>
                </div>
              </EntryCard>
            ))}
          </div>
        ) : (
          <Empty>No certifications found.</Empty>
        )}
      </Card>
    </div>
  );
}
