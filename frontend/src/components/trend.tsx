import { useState, type KeyboardEvent, type PointerEvent } from "react";
import { show } from "../format";
import { formatted, type Format } from "../values";
import { useApi } from "./ui";

interface Point { on: string; value: number | string | null; objects_used: number; warning: string | null }
const NOTE_DAY = /\d{4}-\d\d-\d\d/;
interface History { points: Point[]; note: string | null; today_only?: boolean; first_day: string | null }

const DAY = /^\d{4}-\d\d-\d\d(T[\d:.]+)?$/;
/** A metric can also give a day, or a day with its time. */
export const isDay = (v: unknown): v is string => typeof v === "string" && DAY.test(v);
const at0 = (v: string) => Date.parse(v.length > 10 ? `${v}Z` : `${v}T00:00Z`) / 864e5;

const plain = (v: unknown) => (typeof v === "number" ? v.toLocaleString(undefined, { maximumFractionDigits: 4 }) : show(v));
export const dayName = (iso: string) => new Date(`${iso}T00:00:00Z`).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

/** How one metric or rule moved. ``onPick`` gets the day a person chose, or null for now. */
export function Trend({ ws, name, title, days, fresh, percent, format, onPick }: { ws: string; name: string; title: string; days: number; fresh: string; percent?: boolean; format?: Format; onPick: (day: string | null) => void }) {
  const number = (v: unknown, unit = "%") => formatted(v, format) ?? (percent && v !== null && Number.isFinite(Number(v)) ? `${plain(Math.round(Number(v) * 1e4) / 100)}${unit}` : plain(v));
  const short = (v: number) => dates ? dayName(new Date(v * 864e5).toISOString().slice(0, 10)) : formatted(v, format && { ...format, compact: true, decimals: undefined }) ?? (percent ? number(v) : v.toLocaleString(undefined, { notation: "compact", maximumFractionDigits: 1 }));
  // From 5% to 7% is two points, not "2%".
  const moved = (n: number) => (dates ? `${plain(Math.round(n * 10) / 10)} ${n === 1 ? "day" : "days"}` : format?.style === "percent" || format?.style === "ratio" ? `${plain(Math.round(n * (format.style === "ratio" ? 1e6 : 1e4)) / 1e4)} points` : number(n, " points"));
  const { data, error, loading } = useApi<History>(`/workspaces/${ws}/measures/${name}/history?days=${days}`, [ws, name, days, fresh]);
  const [at, setAt] = useState<number | null>(null);
  if (error) return <p className="xs muted">The past cannot be shown: {error}.</p>;
  if (!data) return <div className="trend" aria-hidden style={{ minHeight: 92 }} />;
  const pts = data.points, dates = pts.some((p) => isDay(p.value)), note = data.note?.replace(NOTE_DAY, dayName);
  const nums = pts.map((p) => (p.value === null || p.value === "" ? null : isDay(p.value) ? at0(p.value) : Number.isFinite(Number(p.value)) ? Number(p.value) : null));
  const known = nums.filter((n): n is number => n !== null);
  if (known.length === 0) return null;
  if (pts.length < 2) return <p className="xs muted">{!data.today_only && "The trend starts tomorrow. "}{note}.</p>;
  const low = Math.min(...known), high = Math.max(...known), last = pts.length - 1;
  const t0 = Date.parse(pts[0].on), span = Date.parse(pts[last].on) - t0;
  const x = (i: number) => ((Date.parse(pts[i].on) - t0) / span) * 100;
  const y = (n: number) => (high === low ? 50 : 94 - ((n - low) / (high - low)) * 88);
  const path = nums.map((n, i) => (n === null ? "" : `${i === 0 || nums[i - 1] === null ? "M" : "L"}${x(i)} ${y(n)}`)).join(" ");
  const i = at === null || at > last ? null : at;
  const say = (k: number) => `${k === last ? "Now" : dayName(pts[k].on)}: ${pts[k].value === null ? "no value" : number(pts[k].value)}`;
  const find = (e: PointerEvent<HTMLElement>) => {
    const box = e.currentTarget.getBoundingClientRect(), want = ((e.clientX - box.left) / box.width) * 100;
    return pts.reduce((best, _, k) => (Math.abs(x(k) - want) < Math.abs(x(best) - want) ? k : best), 0);
  };
  const pick = (k: number) => onPick(k === last ? null : pts[k].on);
  const key = (e: KeyboardEvent) => {
    const to = { ArrowLeft: (i ?? last) - 1, ArrowRight: (i ?? last) + 1, Home: 0, End: last }[e.key];
    if (to !== undefined) { e.preventDefault(); setAt(Math.min(last, Math.max(0, to))); }
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(i ?? last); }
  };
  const mark = i ?? last, change = nums[0] !== null && nums[last] !== null ? nums[last] - nums[0] : null;
  return (
    <div className="trend" data-testid="trend" style={{ opacity: loading ? 0.6 : 1 }}>
      <div className="xs trend-say">{i === null
        ? <span className="muted">{change === null ? "Since" : change === 0 ? "Unchanged since" : `${dates ? change > 0 ? "Later by" : "Earlier by" : change > 0 ? "Up" : "Down"} ${moved(Math.abs(change))} since`} {dayName(pts[0].on)}</span>
        : <><strong>{pts[i].value === null ? "No value" : number(pts[i].value)}</strong> <span className="muted">{i === last ? "now" : dayName(pts[i].on)}</span></>}</div>
      <div className="trend-plot">
        <div className="trend-axis xs muted" aria-hidden><span>{short(high)}</span>{high !== low && <span>{short(low)}</span>}</div>
        <div className="trend-area" role="slider" tabIndex={0} aria-label={`${title} over time. Choose a day to see its objects`} aria-valuemin={0} aria-valuemax={last} aria-valuenow={mark} aria-valuetext={say(mark)}
          onPointerMove={(e) => setAt(find(e))} onPointerLeave={() => setAt(null)} onBlur={() => setAt(null)} onClick={(e) => pick(e.detail ? find(e as unknown as PointerEvent<HTMLElement>) : mark)} onKeyDown={key}>
          <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden><path d={path} fill="none" stroke="var(--accent)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" /></svg>
          {i !== null && <i className="trend-line" style={{ left: `${x(i)}%` }} />}
          {nums[mark] !== null && <i className="trend-dot" style={{ left: `${x(mark)}%`, top: `${y(nums[mark] as number)}%` }} />}
        </div>
      </div>
      {note && <p className="xs muted">{note}.</p>}
      <details className="xs"><summary>Show as a table</summary>
        <div style={{ maxHeight: 180, overflow: "auto" }}><table className="data"><thead><tr><th>End of day</th><th className="num">Value</th><th className="num">Objects</th></tr></thead>
          <tbody>{pts.map((p, k) => <tr key={p.on}><td>{k === last ? "Now" : dayName(p.on)}</td><td className="num">{number(p.value)}</td><td className="num">{p.objects_used}</td></tr>).reverse()}</tbody></table></div>
      </details>
    </div>
  );
}
