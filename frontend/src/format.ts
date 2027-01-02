/** How the comparisons with something that is typed in want it. */
export const PLACEHOLDER: Record<string, string> = { near: "5 km of 19.076, 72.8777", inside: "18.9, 72.7 to 19.3, 73.1", touches: "19.076, 72.8777", like: "AAAAA9999A", not_like: "AAAAA9999A" };
/** What the signs of "looks like" stand for. */
export const SHAPE = "A is a letter, 9 a digit, X either of them, ? any sign and * any number of signs. The rest stands for itself, also a small a or x.";

/** An area or a line as the server keeps it, see areas.py: rings or lines of [latitude, longitude]. */
export interface Drawn { filled: boolean; lines: [number, number][][] }
const KEPT = /^(MULTI)?(POLYGON|LINESTRING) \(/;
export function shapeOf(v: string): Drawn | null {
  const m = KEPT.exec(v);
  if (!m) return null;
  const lines = [...v.matchAll(/\(([-\d][^()]*)\)/g)].map((x) => x[1].split(", ").map((c) => c.split(" ").map(Number).reverse() as [number, number]));
  return lines.length > 0 && lines.every((l) => l.every((c) => c.length === 2 && c.every(Number.isFinite))) ? { filled: m[2] === "POLYGON", lines } : null;
}

export function bytes(n: number | null | undefined): string {
  if (n == null) return "–";
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let v = n / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v < 10 ? v.toFixed(1) : Math.round(v)} ${units[i]}`;
}

export function num(n: number | null | undefined): string {
  if (n == null) return "–";
  return n.toLocaleString();
}

export function pct(n: number | null | undefined): string {
  if (n == null) return "–";
  return `${(n * 100).toFixed(n < 0.1 && n > 0 ? 1 : 0)}%`;
}

export function parse(ts: string): Date {
  // Server timestamps are UTC; some come without a zone suffix.
  return new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(ts) ? ts : `${ts}Z`);
}

export function when(ts: string | null | undefined): string {
  if (!ts) return "–";
  const d = parse(ts);
  const diff = (Date.now() - d.getTime()) / 1000;
  if (diff < 45) return "just now";
  if (diff < 3600) return `${Math.round(diff / 60)} min ago`;
  if (diff < 86400) return `${Math.round(diff / 3600)} h ago`;
  return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

export function clock(ts: string | null | undefined): string {
  if (!ts) return "";
  return parse(ts).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function stamp(ts: string | null | undefined): string {
  if (!ts) return "–";
  return parse(ts).toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

export function show(v: unknown): string {
  if (v === null || v === undefined || v === "") return "–";
  if (Array.isArray(v) && v.every((x) => typeof x !== "object")) {
    // As the server writes a list as one text: a value with such a sign itself, as in "Pune, India", is not two values.
    const signs = v.length > 1 ? /[\n;]/ : /[\n;|,]|^\s*\[/;
    return v.some((x) => signs.test(String(x))) || /^\s*\[/.test(String(v[0])) ? JSON.stringify(v) : v.join("; ") || "–";
  }
  // Groups of fields in one line, as in "Asha, 98200; Ravi, 98111".
  if (Array.isArray(v)) return v.map((x) => (x && typeof x === "object" && !Array.isArray(x) ? Object.values(x).map(show).join(", ") : show(x))).join("; ");
  if (typeof v === "object") return JSON.stringify(v);
  const s = typeof v === "string" && shapeOf(v);
  if (s) return `${s.filled ? "Area" : "Line"} with ${num(s.lines.reduce((n, l) => n + l.length - (s.filled ? 1 : 0), 0))} corners`;
  if (typeof v === "string" && /^\d{4}-\d\d-\d\dT00:00:00$/.test(v)) return v.slice(0, 10); // a day, as Excel writes it
  return String(v).replace(/(.) \[at_[0-9a-f]{20}\]$/s, "$1"); // the number of an attached file, see attached.tsx
}

/** Hands the person a CSV file. The mark at its start tells Excel that it is UTF-8. */
export function saveCsv(text: unknown, name: string) {
  const url = URL.createObjectURL(new Blob(["\ufeff", String(text)], { type: "text/csv" }));
  Object.assign(document.createElement("a"), { href: url, download: `${name}.csv` }).click();
  URL.revokeObjectURL(url);
}

export function title(s: string): string {
  return s.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

export function stateLabel(s: string): string {
  return title(s.toLowerCase());
}

// Stable, theme-safe hues per object type so graph nodes and table chips agree.
const PALETTE = ["#3b7be0", "#14a090", "#c2701b", "#8a5cd6", "#d04a73", "#4f9b2f", "#2c9fc4", "#b8861b", "#6b7d99", "#c0503c"];
export function typeColor(key: string | null | undefined): string {
  if (!key) return "#7d8a9d";
  let h = 0;
  for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0;
  return PALETTE[h % PALETTE.length];
}

/** Names that the server takes as the same, such as Straße and STRASSE. */
export const folded = (s: string) => [...s].map((c) => (c === "ı" ? c : c.toLowerCase().toUpperCase().toLowerCase())).join("");  // one by one: Σ at the end of a word is no other letter
