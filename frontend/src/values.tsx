/** How the values of a property are shown. The server keeps the format; here it is applied, in the way of the reader's own country. */
import { useApi } from "./components/ui";
import { show } from "./format";
import { useSession } from "./state";

export type Style = "number" | "plain" | "currency" | "percent" | "ratio" | "day" | "weekday" | "month" | "ago";
export type ColorOp = "is" | "contains" | "starts" | "below" | "above" | "past" | "within" | "empty" | "always";
export interface Color { op: ColorOp; value: string; color: "red" | "amber" | "green" | "blue" | "grey" }
export interface Format { colors?: Color[]; style?: Style; currency?: string; decimals?: number; compact?: boolean; unit?: string; place?: "first" | "last" }

const NUMBER = /^-?\d+(\.\d+)?$/;
const DAY = /^(\d{4}-\d\d-\d\d)(?:[T ](\d\d:\d\d(?::\d\d)?(?:\.\d+)?)(Z|[+-]\d\d:?\d\d)?)?$/;
const DATES: Record<string, Intl.DateTimeFormatOptions> = {
  day: { day: "numeric", month: "short", year: "numeric" }, weekday: { weekday: "long", day: "numeric", month: "long", year: "numeric" }, month: { month: "long", year: "numeric" },
};

function numberText(v: string, f: Format): string | null {
  // A number has about 15 digits of its own. More than that would be rounded, so the value is shown as it is.
  if (!NUMBER.test(v) || v.replace(/\D/g, "").length > 15) return null;
  const n = Number(v) / (f.style === "percent" ? 100 : 1), own = Math.min(v.split(".")[1]?.length ?? 0, 6);
  const text = n.toLocaleString(undefined, {
    useGrouping: f.style !== "plain",
    ...(f.style === "currency" ? { style: "currency", currency: f.currency } : f.style === "percent" || f.style === "ratio" ? { style: "percent" } : {}),
    ...(f.compact ? { notation: "compact", maximumFractionDigits: f.decimals ?? 1 } : f.decimals !== undefined ? { minimumFractionDigits: f.decimals, maximumFractionDigits: f.decimals }
      : f.style === "currency" ? {} : { maximumFractionDigits: f.style === "ratio" ? Math.max(own - 2, 0) : own }),
  });
  return f.unit ? `${text} ${f.unit}` : text;
}

function dateText(v: string, style: Style): string | null {
  const [, day, time, zone] = DAY.exec(v) ?? [];
  // Without a zone it is the day and hour that the file says, wherever the reader is.
  const at = day ? new Date(`${day}T${time ?? "00:00"}${zone ?? "Z"}`) : null;
  if (!at || Number.isNaN(at.getTime())) return null;
  const timeZone = zone ? undefined : "UTC";
  if (style === "ago") {
    const days = daysUntil(v) ?? 0, far = Math.abs(days);
    const words = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
    return far < 60 ? words.format(days, "day") : far < 730 ? words.format(Math.round(days / 30.44), "month") : words.format(Math.round(days / 365.25), "year");
  }
  return at.toLocaleString(undefined, { ...DATES[style], ...(time && style !== "month" ? { hour: "2-digit", minute: "2-digit" } : {}), timeZone });
}

/** The value in its format, or null when it has none or does not fit it. */
export function formatted(v: unknown, f?: Format): string | null {
  if (!f?.style || (typeof v !== "number" && typeof v !== "string")) return null;
  return f.style in DATES || f.style === "ago" ? dateText(String(v), f.style) : numberText(String(v), f);
}

/** Whole days from the reader's today to the day of the value. Without a zone it is the day that the file says. */
function daysUntil(v: string): number | null {
  const [, day, time, zone] = DAY.exec(v) ?? [];
  const at = day ? new Date(`${day}T${time ?? "00:00"}${zone ?? "Z"}`) : null;
  if (!at || Number.isNaN(at.getTime())) return null;
  const now = new Date(), there = zone ? Date.UTC(at.getFullYear(), at.getMonth(), at.getDate()) : Date.UTC(at.getUTCFullYear(), at.getUTCMonth(), at.getUTCDate());
  return Math.round((there - Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())) / 864e5);
}

function fits(v: unknown, c: Color): boolean {
  const empty = v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length);
  if (c.op === "empty" || c.op === "always") return c.op === "always" || empty;
  if (empty || typeof v === "object") return false;
  const text = String(v), number = NUMBER.test(text) ? Number(text) : null, days = c.op === "past" || c.op === "within" ? daysUntil(text) : null;
  const a = text.trim().toLocaleLowerCase(), b = c.value.toLocaleLowerCase();
  switch (c.op) {
    case "is": return a === b || (number !== null && NUMBER.test(c.value) && number === Number(c.value));
    case "contains": return a.includes(b);
    case "starts": return a.startsWith(b);
    case "below": return number !== null && number < Number(c.value);
    case "above": return number !== null && number > Number(c.value);
    case "past": return days !== null && days < 0;
    default: return days !== null && days >= 0 && days <= Number(c.value);
  }
}

const BADGE = { red: "badge bad", amber: "badge warn", green: "badge ok", blue: "badge info", grey: "badge" };
/** The look of the first colour that fits the stored value. */
export const colored = (v: unknown, f?: Format) => { const c = f?.colors?.find((x) => fits(v, x)); return c && BADGE[c.color]; };

/** A value as it should be read. Pointing at it shows what is stored. */
export function Value({ v, f, plain = show }: { v: unknown; f?: Format; plain?: (v: unknown) => string }) {
  const text = formatted(v, f), look = colored(v, f);
  return text === null && !look ? <>{plain(v)}</> : <span className={look} title={text === null ? undefined : String(v)}>{text ?? plain(v)}</span>;
}

/** The format of a property of a type or interface. Someone who may see only some records gets those of a record with the record. */
export function useFormats(ws: string): (type?: string | null, property?: string | null) => Format | undefined {
  const { workspaces } = useSession();
  const own = workspaces.find((w) => w.id === ws);
  const { data } = useApi<{ formats: Record<string, Record<string, Format>> }>(!own || own.limited ? null : `/workspaces/${ws}/ontology/formats`, [ws]);
  return (type, property) => (type && property ? data?.formats[type]?.[property] : undefined);
}

const RANK = { first: 0, last: 2 };
export const rank = (f?: Format) => (f?.place ? RANK[f.place] : 1);
