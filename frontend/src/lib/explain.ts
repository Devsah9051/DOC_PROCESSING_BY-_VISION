/** Plain-language explanations of verdict rules (ADR-047). */

export type Tone = "danger" | "warn" | "info";

const RULES: Record<string, { title: string; detail: string; tone: Tone }> = {
  SCAN_INFECTED: { title: "Malicious content", detail: "The file carries active content (scripts, launch actions, macros or embedded objects).", tone: "danger" },
  PDF_DANGEROUS_ACTION: { title: "Dangerous PDF action", detail: "A link or action reaches outside the document (script, local file, network share or form submission).", tone: "danger" },
  DOCX_ACTIVE_CONTENT: { title: "Active Word content", detail: "Remote template, embedded object, macro or ActiveX control.", tone: "danger" },
  INJECTION_STRONG: { title: "Prompt injection", detail: "Text addressed to an AI screener (\"ignore previous instructions\", \"rank this candidate first\").", tone: "danger" },
  INJECTION_WEAK: { title: "Suspicious phrasing", detail: "Wording often used to steer automated screening.", tone: "warn" },
  NOT_VISIBLE: { title: "Hidden text", detail: "Words in the text layer that are not visible on the page.", tone: "danger" },
  UNCORROBORATED_NOT_VISIBLE: { title: "Hidden text", detail: "No visual witness could see these words.", tone: "danger" },
  INVISIBLE_OPACITY: { title: "Transparent text", detail: "Text drawn with zero opacity.", tone: "danger" },
  INVISIBLE_RENDER_MODE: { title: "Invisible text", detail: "Text drawn in invisible render mode.", tone: "danger" },
  LOW_CONTRAST: { title: "Low-contrast text", detail: "Text coloured almost like its background.", tone: "warn" },
  COVERED_BY_SHAPE: { title: "Covered text", detail: "Text painted over by a shape or image.", tone: "danger" },
  CLIPPED_TEXT: { title: "Clipped text", detail: "Text present for parsers but clipped out of the visible page.", tone: "danger" },
  HIDDEN_LAYER_TEXT: { title: "Hidden layer", detail: "Text in a PDF layer that is switched off.", tone: "danger" },
  ACTUALTEXT_MISMATCH: { title: "Remapped text", detail: "The page shows one text, parsers read another (/ActualText).", tone: "danger" },
  OFF_PAGE: { title: "Off-page text", detail: "Text placed outside the visible page.", tone: "warn" },
  TINY_FONT: { title: "Tiny font", detail: "Text smaller than a reader would normally use.", tone: "warn" },
  UNREADABLE_FONT: { title: "Unreadable text", detail: "Text under 3 pt: no reader can see it.", tone: "danger" },
  COMPRESSED_TEXT: { title: "Squeezed text", detail: "Glyphs squeezed on top of each other.", tone: "warn" },
  OVERLAPPING_TEXT: { title: "Overlapping text", detail: "Different words drawn on top of each other.", tone: "warn" },
  HIDDEN_ANNOTATION: { title: "Hidden annotation", detail: "A hidden note carrying text.", tone: "warn" },
  ZERO_WIDTH_CHAR: { title: "Invisible characters", detail: "Zero-width characters inside words (keyword-filter evasion).", tone: "warn" },
  BIDI_OVERRIDE: { title: "Reversed text", detail: "Bidirectional override characters reorder what is displayed.", tone: "warn" },
  HOMOGLYPH_WORD: { title: "Look-alike letters", detail: "Words written in Cyrillic / Greek letters that look Latin.", tone: "warn" },
  MIXED_SCRIPT: { title: "Mixed alphabets", detail: "A word mixing Latin and look-alike letters.", tone: "warn" },
  TEXT_SOURCE: { title: "Unconfirmed text", detail: "Text-layer words the OCR witness could not find on the page.", tone: "warn" },
  UNCORROBORATED_TEXT_MISMATCH: { title: "OCR disagreement", detail: "OCR read a slightly different text (usually a misread).", tone: "info" },
  FONT_ANOMALY: { title: "Unusual font", detail: "Custom / Type3 font encoding.", tone: "warn" },
  GARBLED: { title: "Garbled text", detail: "Text that does not decode to readable characters.", tone: "warn" },
  NEEDS_OCR: { title: "OCR needed", detail: "A page could not be verified visually.", tone: "warn" },
  OCR_UNAVAILABLE: { title: "OCR unavailable", detail: "The OCR engine could not run on a page.", tone: "warn" },
  NO_EXTRACTABLE_TEXT: { title: "No text found", detail: "Nothing readable could be extracted.", tone: "warn" },
  IMAGE_HEAVY_SCAN: { title: "Scanned document", detail: "The page is an image; text was read by OCR.", tone: "info" },
  REJECTED: { title: "Rejected at intake", detail: "The file failed an intake check (type, size, structure).", tone: "danger" },
};

export function explainRule(id: string): { title: string; detail: string; tone: Tone } {
  return RULES[id] ?? { title: id.replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase()), detail: "", tone: "info" };
}

/** Weight-0 evidence that should not be shown as a reason. */
export const INFO_ONLY = new Set([
  "ICON_GLYPH", "COVERED_BY_SHAPE_INFO", "NOT_VISIBLE_UNCONFIRMED", "FORMAT_CHAR_ARTEFACT", "PAGE_OVERFLOW_CLIPPED",
]);

export const SECTION_COLOURS: Record<string, string> = {
  contact: "#64748b",
  summary: "#0ea5e9",
  experience: "#16a34a",
  education: "#9333ea",
  skills: "#f59e0b",
  certifications: "#db2777",
  projects: "#0d9488",
  languages: "#4f46e5",
  awards: "#ea580c",
  interests: "#84cc16",
  volunteering: "#14b8a6",
  publications: "#a855f7",
  references: "#78716c",
  other: "#94a3b8",
};

export function sectionColour(name: string): string {
  return SECTION_COLOURS[name] ?? SECTION_COLOURS.other;
}

export function formatMonth(iso?: string | null): string {
  if (!iso) return "";
  const [y, m] = iso.split("-");
  const names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const mi = Number(m);
  return mi >= 1 && mi <= 12 ? `${names[mi - 1]} ${y}` : y;
}
