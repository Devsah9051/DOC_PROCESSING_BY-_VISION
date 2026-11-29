import type { ContentTree as ContentTreeData } from "@/types";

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
      <Card title="Personal">
        <div className="space-y-2">
          <Row label="Name" value={p.name} />
          <Row label="Title" value={p.title} />
          <Row label="Email" value={p.email} />
          <Row label="Phone" value={p.phone} />
          <Row label="Location" value={p.location} />
          {p.links?.length ? <Chips items={p.links} /> : null}
        </div>
      </Card>

      <Card title="Skills" count={skills.reduce((n, c) => n + (c.items?.length ?? 0), 0)}>
        {skills.length ? (
          <div className="space-y-3">
            {skills.map((c, i) => (
              <div key={i} className="min-w-0">
                <div className="text-xs font-semibold uppercase tracking-wide text-ink-500">{c.category}</div>
                <Chips items={c.items} />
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
              <article key={i} className="min-w-0 rounded-xl border border-ink-100 bg-ink-50/40 p-3">
                <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-2">
                  <h5 className="min-w-0 break-words text-sm font-semibold text-ink-900">
                    {[e.role, e.org].filter(Boolean).join(" · ") || "Entry"}
                  </h5>
                  <span className="text-xs text-ink-500">{dateRange(e.start, e.end, e.is_present)}</span>
                </div>
                <Chips items={e.technologies} />
                <BulletList items={e.work} />
                <BulletList items={e.achievements} />
              </article>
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
              <article key={i} className="min-w-0 rounded-xl border border-ink-100 bg-ink-50/40 p-3">
                <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-2">
                  <h5 className="min-w-0 break-words text-sm font-semibold text-ink-900">{pr.name || "Project"}</h5>
                  <span className="text-xs text-ink-500">{dateRange(pr.start, pr.end, pr.is_present)}</span>
                </div>
                {pr.role && <div className="mt-1 text-xs text-ink-500">{pr.role}</div>}
                <Chips items={pr.technologies} />
                <BulletList items={pr.work} />
                <BulletList items={pr.achievements} />
              </article>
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
              <div key={i} className="min-w-0 rounded-xl border border-ink-100 bg-ink-50/40 p-3 text-sm">
                <div className="break-words font-medium text-ink-900">{ed.institution || "—"}</div>
                <div className="break-words text-ink-600">{[ed.degree, ed.field].filter(Boolean).join(", ")}</div>
                <div className="text-xs text-ink-500">
                  {dateRange(ed.start, ed.end)} {ed.score ? `· ${ed.score}` : ""}
                </div>
              </div>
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
              <div key={i} className="min-w-0 rounded-xl border border-ink-100 bg-ink-50/40 p-3 text-sm">
                <div className="break-words font-medium text-ink-900">{c.name || "—"}</div>
                <div className="break-words text-xs text-ink-500">
                  {[c.issuer, c.date].filter(Boolean).join(" · ")}
                </div>
              </div>
            ))}
          </div>
        ) : (
          <Empty>No certifications found.</Empty>
        )}
      </Card>
    </div>
  );
}
