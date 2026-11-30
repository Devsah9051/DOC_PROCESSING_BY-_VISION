"""Generate the labelled evaluation set (ADR-041 Phase 0.4).

20 SYNTHETIC CVs (fictional people, no real data) with varied templates and a
ground-truth JSON each, written to tests/fixtures/eval/. Deterministic: running
it twice produces the same files.

    PYTHONPATH=. python scripts/eval/generate_eval_set.py

Templates: single column, sidebar, two columns, letter-spaced headings, icon
rows, tables, FR + EN, wrapped headings, multi-page, sub-sections.
Ground truth per CV: name, level-1 sections (canonical label, heading text,
level, first/last body line), sub-sections (level 2), entries (org, role,
start, end) per section.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

import pymupdf

OUT = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "eval"
W, H = 612, 792

FIRST = ["Lena", "Marc", "Sofia", "Karim", "Julia", "Theo", "Nadia", "Pavel", "Ines", "Omar",
         "Clara", "Hugo", "Maya", "Yanis", "Elsa", "Victor", "Lucia", "Samir", "Alice", "Noah"]
LAST = ["Vermont", "Delacroix", "Brennan", "Okafor", "Lindqvist", "Moreau", "Haddad", "Novak",
        "Ferreira", "Castell", "Duval", "Petrov", "Sandoval", "Keller", "Marchetti", "Rousseau",
        "Albescu", "Tanaka", "Weller", "Garnier"]
ORGS = ["Northwind Labs", "Acme Robotics", "Blue Harbor Bank", "Orion Systems", "Cedar Health",
        "Lumen Analytics", "Atlas Logistics", "Vertex Energy", "Quartz Media", "Helios Software"]
ROLES_EN = ["Software Engineer", "Data Analyst", "Backend Developer", "Project Manager", "QA Engineer",
            "DevOps Engineer", "Product Designer", "Machine Learning Engineer"]
ROLES_FR = ["Ingenieur Logiciel", "Analyste de Donnees", "Developpeur Backend", "Chef de Projet",
            "Ingenieur DevOps", "Consultant Data"]
SCHOOLS = ["Universite de Lyon", "Technical University of Delft", "Ecole Centrale Nantes",
           "University of Leeds", "Politecnico di Torino"]
DEGREES = ["MSc Computer Science", "BSc Mathematics", "Master Informatique", "Licence Informatique",
           "MEng Electrical Engineering"]
SKILLS = ["Python", "Java", "SQL", "Docker", "Kubernetes", "React", "TypeScript", "AWS", "Linux", "Git"]

HEAD = {
    "en": {"summary": "PROFILE", "experience": "EXPERIENCE", "education": "EDUCATION", "skills": "SKILLS",
           "projects": "PROJECTS", "certifications": "CERTIFICATIONS", "contact": "CONTACT"},
    "fr": {"summary": "PROFIL", "experience": "EXPERIENCE PROFESSIONNELLE", "education": "FORMATION",
           "skills": "COMPETENCES", "projects": "PROJETS", "certifications": "CERTIFICATIONS",
           "contact": "COORDONNEES"},
}
MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class Doc:
    def __init__(self):
        self.doc = pymupdf.open()
        self.page = self.doc.new_page(width=W, height=H)
        self.pno = 0

    def new_page(self):
        self.page = self.doc.new_page(width=W, height=H)
        self.pno += 1

    def text(self, x, y, s, size=10, bold=False, font=None, color=(0, 0, 0)):
        self.page.insert_text((x, y), s, fontsize=size, fontname=font or ("hebo" if bold else "helv"), color=color)

    def save(self, path: Path):
        self.doc.save(str(path), garbage=3, deflate=True, no_new_id=True)
        self.doc.close()


def _date(rng: random.Random, start_year: int, fmt: str):
    m = rng.randint(1, 12)
    if fmt == "year":
        return str(start_year), f"{start_year:04d}-01-01"
    if fmt == "num":
        return f"{m:02d}/{start_year}", f"{start_year:04d}-{m:02d}-01"
    return f"{MONTHS_EN[m - 1]} {start_year}", f"{start_year:04d}-{m:02d}-01"


def make_cv(i: int) -> tuple[Doc, dict]:
    rng = random.Random(1000 + i)
    lang = "fr" if i % 3 == 1 else "en"
    template = ["single", "sidebar", "two_col", "letter_spaced", "icons", "table", "wrapped",
                "multipage", "subsections", "single"][i % 10]
    name = f"{FIRST[i]} {LAST[i]}"
    roles = ROLES_FR if lang == "fr" else ROLES_EN
    date_fmt = ["month", "num", "year"][i % 3]
    heads = HEAD[lang]
    d = Doc()
    truth = {"id": f"eval_{i:02d}", "template": template, "lang": lang, "name": name,
             "sections": [], "entries": []}

    # ---- header / name band ----
    d.text(50, 60, name, size=20, bold=True)
    title = rng.choice(roles)
    d.text(50, 80, title, size=11)
    email = f"{FIRST[i].lower()}.{LAST[i].lower()}@example.org"
    phone = f"+33 6 {rng.randint(10, 99)} {rng.randint(10, 99)} {rng.randint(10, 99)} {rng.randint(10, 99)}"
    if template == "icons":
        d.text(50, 98, "*", size=9, font="zadb")  # icon glyph (ZapfDingbats)
        d.text(62, 98, email, size=9)
        d.text(230, 98, "(", size=9, font="zadb")
        d.text(242, 98, phone, size=9)
    else:
        d.text(50, 98, f"{email} | {phone}", size=9)
    truth["email"] = email
    truth["phone"] = phone

    # ---- body layout ----
    def heading(x, y, label, sub=None):
        text = heads[label] if sub is None else sub
        if template == "letter_spaced" and sub is None:
            cx = x
            for ch in text:
                if ch == " ":
                    cx += 9
                    continue
                d.text(cx, y, ch, size=12, bold=True)
                cx += 11
        elif template == "wrapped" and sub is None and " " in text:
            a, b = text.split(" ", 1)
            d.text(x, y, a, size=12, bold=True)
            d.text(x, y + 13, b, size=12, bold=True)
            y += 13
        else:
            d.text(x, y, text, size=12 if sub is None else 10.5, bold=True)
        return y + (18 if sub is None else 15)

    def section(label, x, y, lines, width=470):
        sec = {"label": label, "heading": heads[label], "level": 1, "page": d.pno, "lines": []}
        y = heading(x, y, label)
        for ln in lines:
            if y > H - 60:
                d.new_page()
                y = 60
            if isinstance(ln, tuple):  # (text, bold)
                d.text(x, y, ln[0], size=10, bold=ln[1])
                sec["lines"].append(ln[0])
            else:
                d.text(x, y, ln, size=10)
                sec["lines"].append(ln)
            y += 14
        sec["first_line"] = sec["lines"][0] if sec["lines"] else None
        sec["last_line"] = sec["lines"][-1] if sec["lines"] else None
        del sec["lines"]
        truth["sections"].append(sec)
        return y + 12

    def experience_lines(n, table=False):
        out = []
        year = 2024
        for k in range(n):
            org = ORGS[(i + k) % len(ORGS)]
            role = roles[(i + k) % len(roles)]
            end_year = year
            start_year = year - rng.randint(1, 3)
            s_txt, s_iso = _date(rng, start_year, date_fmt)
            if k == 0:
                e_txt, e_iso, present = ("Present" if lang == "en" else "Present"), None, True
            else:
                e_txt, e_iso = _date(rng, end_year, date_fmt)
                present = False
            if table:
                out.append(f"{org} | {role} | {s_txt} - {e_txt}")
            else:
                out.append((f"{org} | {role} {s_txt} - {e_txt}", True))
            out.append(f"- {rng.choice(['Built', 'Led', 'Designed', 'Automated'])} "
                       f"{rng.choice(['data pipelines', 'REST APIs', 'test suites', 'cloud migration'])}")
            truth["entries"].append({"section": "experience", "org": org, "role": role,
                                     "start": s_iso, "end": e_iso, "is_present": present})
            year = start_year
        return out

    def education_lines():
        school = SCHOOLS[i % len(SCHOOLS)]
        degree = DEGREES[i % len(DEGREES)]
        y0 = 2010 + i % 6
        truth["entries"].append({"section": "education", "org": school, "role": degree,
                                 "start": f"{y0:04d}-01-01", "end": f"{y0 + 3:04d}-01-01", "is_present": False})
        return [f"{school} | {degree} {y0} - {y0 + 3}"]

    skills = ", ".join(rng.sample(SKILLS, 5))
    if template in ("sidebar", "two_col"):
        # left narrow column: skills + certifications; right: experience + education
        left_x, right_x = 40, 230
        yl = section("skills", left_x, 140, [s.strip() for s in skills.split(",")], width=160)
        section("certifications", left_x, yl, ["AWS Practitioner 2022"], width=160)
        yr = section("experience", right_x, 140, experience_lines(2 + i % 2))
        section("education", right_x, yr, education_lines())
    else:
        y = section("summary", 50, 140, ["Engineer focused on reliable data systems."])
        n_exp = 4 if template == "multipage" else 2 + i % 2
        if template == "multipage":
            y = H - 160  # force the experience section across the page break
        y = section("experience", 50, y, experience_lines(n_exp, table=template == "table"))
        y = section("education", 50, y, education_lines())
        if template == "subsections":
            sec = {"label": "skills", "heading": heads["skills"], "level": 1, "page": d.pno}
            y = heading(50, y, "skills")
            subs = [("Technical" if lang == "en" else "Techniques", skills),
                    ("Soft skills" if lang == "en" else "Transversales", "Teamwork, Communication")]
            sec["children"] = []
            for sub_name, content in subs:
                y = heading(50, y, "skills", sub=sub_name)
                d.text(50, y, content, size=10)
                sec["children"].append({"label": "skills", "heading": sub_name, "level": 2,
                                        "first_line": content, "last_line": content})
                y += 20
            sec["first_line"] = subs[0][0]
            sec["last_line"] = subs[-1][1]
            truth["sections"].append(sec)
        else:
            section("skills", 50, y, [skills])
    return d, truth


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    index = []
    for i in range(20):
        d, truth = make_cv(i)
        pdf = OUT / f"{truth['id']}.pdf"
        d.save(pdf)
        (OUT / f"{truth['id']}.json").write_text(json.dumps(truth, indent=2, ensure_ascii=False), encoding="utf-8")
        index.append({"id": truth["id"], "template": truth["template"], "lang": truth["lang"]})
    (OUT / "index.json").write_text(json.dumps(index, indent=2), encoding="utf-8")
    print(f"wrote {len(index)} synthetic CVs to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
