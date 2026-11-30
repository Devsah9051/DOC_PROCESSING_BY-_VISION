import { useJobStore } from "@/store/useJobStore";
import { explainRule, formatMonth, INFO_ONLY, sectionColour } from "@/lib/explain";
import {
  AlertTriangle, Briefcase, CheckCircle2, GraduationCap, Info, Link2, Mail, MapPin, Phone, ScanText, ShieldAlert,
  Sparkles, User,
} from "lucide-react";

const TIER_STYLE: Record<string, { box: string; icon: typeof CheckCircle2; label: string; text: string }> = {
  CLEAN: { box: "border-emerald-200 bg-emerald-50 text-emerald-800", icon: CheckCircle2, label: "Clean",
    text: "No hidden or manipulated content was found." },
  REVIEW: { box: "border-amber-200 bg-amber-50 text-amber-900", icon: AlertTriangle, label: "Needs review",
    text: "Something unusual was found. A person should check the reasons below." },
  QUARANTINE: { box: "border-rose-200 bg-rose-50 text-rose-800", icon: ShieldAlert, label: "Quarantined",
    text: "The document contains hidden, manipulated or malicious content. Its extracted data is not trusted." },
};

function Field({ icon: Icon, value, label }: { icon: typeof Mail; value?: string | null; label: string }) {
  return (
    <div className="flex min-w-0 items-center gap-2 text-sm">
      <Icon className="h-4 w-4 shrink-0 text-ink-400" aria-hidden="true" />
      <span className="sr-only">{label}</span>
      {value ? <span className="min-w-0 break-words text-ink-800">{value}</span> : <span className="text-ink-400">not found</span>}
    </div>
  );
}

function Card({ title, icon: Icon, count, children }: { title: string; icon: typeof Mail; count?: number; children: React.ReactNode }) {
  return (
    <section className="rounded-2xl border border-ink-100 bg-white p-4 shadow-sm sm:p-5">
      <h3 className="mb-3 flex items-center gap-2 text-sm font-semibold text-ink-900">
        <Icon className="h-4 w-4 text-brand-700" aria-hidden="true" />
        {title}
        {count !== undefined && <span className="rounded-full bg-ink-100 px-2 py-0.5 text-[10px] font-semibold text-ink-600">{count}</span>}
      </h3>
      {children}
    </section>
  );
}

function humanDuration(months: number): string {
  const y = Math.floor(months / 12);
  const m = months % 12;
  const parts = [y ? `${y} yr${y > 1 ? "s" : ""}` : "", m ? `${m} mo` : ""].filter(Boolean);
  return parts.join(" ") || "< 1 mo";
}

export function ProfileView({ onShowDocument }: { onShowDocument?: () => void }) {
  const result = useJobStore((s) => s.result);
  if (!result) return null;
  const tree = result.structure_content_tree ?? {};
  const p = tree.personal ?? {};
  const tier: string = result.file_state?.risk_tier ?? result.verdict?.status ?? "CLEAN";
  const style = TIER_STYLE[tier] ?? TIER_STYLE.REVIEW;
  const findings: { rule_id: string; evidence?: string; page?: number | null }[] = result.verdict?.findings ?? [];
  // informational evidence (scan notice, OCR misreads) is not a reason for the verdict
  const reasons = Array.from(new Map(findings
    .filter((f) => !INFO_ONLY.has(f.rule_id) && explainRule(f.rule_id).tone !== "info")
    .map((f) => [f.rule_id, f])).values());
  const rules: string[] = result.verdict?.rules ?? [];
  const tokens: { source?: string }[] = result.tokens ?? [];
  const ocrShare = tokens.length ? tokens.filter((t) => t.source === "ocr").length / tokens.length : 0;
  const sections: { name: string; level?: number }[] = (result.sections ?? []).filter((s: any) => (s.level ?? 1) === 1);
  const skills = result.normalised_tokens ?? [];
  const mapped = skills.filter((s) => s.status !== "UNMAPPED");
  const unmapped = skills.filter((s) => s.status === "UNMAPPED");
  const experience = tree.experience ?? [];
  const education = tree.education ?? [];
  const TierIcon = style.icon;

  return (
    <div className="space-y-4">
      <div role="status" className={`rounded-2xl border p-4 sm:p-5 ${style.box}`}>
        <div className="flex items-start gap-3">
          <TierIcon className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
          <div className="min-w-0 flex-1">
            <p className="text-sm font-semibold">{style.label}</p>
            <p className="mt-0.5 text-sm opacity-90">{style.text}</p>
            {reasons.length > 0 && (
              <ul className="mt-3 space-y-1.5">
                {reasons.map((f) => {
                  const e = explainRule(f.rule_id);
                  return (
                    <li key={f.rule_id} className="text-sm">
                      <span className="font-semibold">{e.title}</span>
                      {e.detail && <span className="opacity-90"> — {e.detail}</span>}
                      {typeof f.page === "number" && <span className="opacity-70"> (page {f.page + 1})</span>}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </div>
      </div>

      {(ocrShare > 0.5 || rules.includes("IMAGE_HEAVY_SCAN")) && (
        <div className="flex items-start gap-2 rounded-xl border border-brand-100 bg-brand-50 p-3 text-xs text-brand-900">
          <ScanText className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <p>
            This is a scanned or photographed document: its text was read by OCR, so small misreads are possible.
            {onShowDocument && (
              <button type="button" onClick={onShowDocument} className="ml-1 font-semibold underline">
                Compare with the page
              </button>
            )}
          </p>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <section className="rounded-2xl border border-ink-100 bg-white p-4 shadow-sm sm:p-5 lg:col-span-1">
          <div className="flex items-center gap-3">
            <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-brand-50 text-brand-700">
              <User className="h-5 w-5" aria-hidden="true" />
            </div>
            <div className="min-w-0">
              <p className="break-words text-base font-semibold text-ink-900">{p.name ?? "Name not found"}</p>
              {p.title && <p className="break-words text-xs text-ink-500">{p.title}</p>}
            </div>
          </div>
          <div className="mt-4 space-y-2">
            <Field icon={Mail} value={p.email} label="Email" />
            <Field icon={Phone} value={p.phone} label="Phone" />
            <Field icon={MapPin} value={p.location} label="Location" />
            {(p.links ?? []).slice(0, 3).map((l) => (
              <Field key={l} icon={Link2} value={l} label="Link" />
            ))}
          </div>
          <div className="mt-4 border-t border-ink-100 pt-3">
            <p className="mb-2 text-[10px] font-semibold uppercase tracking-wide text-ink-500">Sections found</p>
            <div className="flex flex-wrap gap-1.5">
              {sections.filter((s) => s.name !== "contact").map((s, i) => (
                <span key={i} className="inline-flex items-center gap-1 rounded-full bg-ink-50 px-2 py-0.5 text-[11px] text-ink-700">
                  <span className="h-2 w-2 rounded-full" style={{ background: sectionColour(s.name) }} aria-hidden="true" />
                  {s.name}
                </span>
              ))}
              {sections.length <= 1 && <span className="text-xs text-ink-400">none</span>}
            </div>
          </div>
        </section>

        <div className="space-y-4 lg:col-span-2">
          <Card title="Experience" icon={Briefcase} count={experience.length}>
            {experience.length === 0 ? (
              <p className="text-sm text-ink-400">No experience entries extracted.</p>
            ) : (
              <ol className="relative space-y-4 border-l border-ink-200 pl-4">
                {experience.map((e, i) => (
                  <li key={i} className="relative">
                    <span className="absolute -left-[21px] top-1.5 h-2.5 w-2.5 rounded-full bg-emerald-500 ring-4 ring-white" aria-hidden="true" />
                    <p className="break-words text-sm font-semibold text-ink-900">{e.role ?? "Role not found"}</p>
                    <p className="break-words text-sm text-ink-600">{e.org ?? "Organisation not found"}</p>
                    <p className="mt-0.5 text-xs text-ink-500">
                      {formatMonth(e.start) || "?"} – {e.is_present ? "Present" : formatMonth(e.end) || "?"}
                      {e.duration_months ? <span> · {humanDuration(e.duration_months)}</span> : null}
                      {e.completeness === "PARTIAL" && <span className="ml-1 rounded bg-amber-50 px-1 text-amber-700">partial</span>}
                    </p>
                    {(e.achievements?.length || e.work?.length) ? (
                      <ul className="mt-1 list-disc space-y-0.5 pl-4 text-xs text-ink-600">
                        {[...(e.achievements ?? []), ...(e.work ?? [])].slice(0, 4).map((w, j) => (
                          <li key={j} className="break-words">{w}</li>
                        ))}
                      </ul>
                    ) : null}
                  </li>
                ))}
              </ol>
            )}
          </Card>

          <Card title="Education" icon={GraduationCap} count={education.length}>
            {education.length === 0 ? (
              <p className="text-sm text-ink-400">No education entries extracted.</p>
            ) : (
              <ul className="space-y-2">
                {education.map((e, i) => (
                  <li key={i} className="min-w-0">
                    <p className="break-words text-sm font-semibold text-ink-900">{e.degree ?? "Degree not found"}</p>
                    <p className="break-words text-sm text-ink-600">
                      {e.institution ?? "Institution not found"}
                      {e.end && <span className="text-ink-500"> · {e.end.slice(0, 4)}</span>}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card title="Skills" icon={Sparkles} count={skills.length}>
            {skills.length === 0 ? (
              <p className="text-sm text-ink-400">No skills extracted.</p>
            ) : (
              <div className="space-y-2">
                <div className="flex flex-wrap gap-1.5">
                  {mapped.map((s, i) => (
                    <span key={i} title={s.skill !== s.canonical ? `written as “${s.skill}”` : undefined}
                      className="rounded-full bg-brand-50 px-2.5 py-1 text-xs font-medium text-brand-800 ring-1 ring-brand-100">
                      {s.canonical}
                    </span>
                  ))}
                </div>
                {unmapped.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {unmapped.map((s, i) => (
                      <span key={i} className="rounded-full bg-ink-50 px-2.5 py-1 text-xs text-ink-600 ring-1 ring-ink-100">{s.skill}</span>
                    ))}
                  </div>
                )}
                <p className="flex items-center gap-1 text-[11px] text-ink-400">
                  <Info className="h-3 w-3" aria-hidden="true" /> Blue: matched to the skill taxonomy · grey: kept as written
                </p>
              </div>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}
