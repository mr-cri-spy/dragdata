import { useState, type KeyboardEvent, type PointerEvent } from "react";
import { num, show } from "../format";
import { dayName } from "./trend";

interface Point { at: string; value: number | string; low?: number | string; high?: number | string }
export interface Series { points: Point[]; count: number; left_out: number; averages: boolean; latest: number | string }

export const isSeries = (v: unknown): v is Series => typeof v === "object" && v !== null && Array.isArray((v as Series).points);
/** A line in a few words, for where there is no room to draw it. */
export const inWords = (s: Series) => `${num(s.count)} ${s.count === 1 ? "value" : "values"}, the last ${show(s.latest)}`;

const ms = (at: string) => Date.parse(at.includes("T") ? `${at}Z` : `${at}T00:00:00Z`);
const when = (at: string) => `${dayName(at.slice(0, 10))}${at.includes("T") ? `, ${at.slice(11, 16)}` : ""}`;
const short = (v: number) => v.toLocaleString(undefined, { notation: "compact", maximumFractionDigits: 2 });

/** The numbers of linked records over time. A long line shows averages, with the lowest and highest of each stretch behind them. */
export function SeriesLine({ name, of }: { name: string; of: Series }) {
  const [at, setAt] = useState<number | null>(null);
  const pts = of.points, last = pts.length - 1;
  const lows = pts.map((p) => Number(p.low ?? p.value)), highs = pts.map((p) => Number(p.high ?? p.value));
  const low = lows.reduce((a, b) => Math.min(a, b)), high = highs.reduce((a, b) => Math.max(a, b));
  const t0 = ms(pts[0].at), span = ms(pts[last].at) - t0;
  const x = (k: number) => (span ? ((ms(pts[k].at) - t0) / span) * 100 : 50);
  const y = (n: number) => (high === low ? 50 : 94 - ((n - low) / (high - low)) * 88);
  const path = pts.map((p, k) => `${k ? "L" : "M"}${x(k)} ${y(Number(p.value))}`).join(" ");
  const band = of.averages ? `${highs.map((v, k) => `${k ? "L" : "M"}${x(k)} ${y(v)}`).join(" ")} ${lows.map((v, k) => `L${x(k)} ${y(v)}`).reverse().join(" ")} Z` : null;
  const find = (e: PointerEvent<HTMLElement>) => {
    const box = e.currentTarget.getBoundingClientRect(), want = ((e.clientX - box.left) / box.width) * 100;
    return pts.reduce((best, _, k) => (Math.abs(x(k) - want) < Math.abs(x(best) - want) ? k : best), 0);
  };
  const key = (e: KeyboardEvent) => {
    const to = { ArrowLeft: (at ?? last) - 1, ArrowRight: (at ?? last) + 1, Home: 0, End: last }[e.key];
    if (to !== undefined) { e.preventDefault(); setAt(Math.min(last, Math.max(0, to))); }
  };
  const mark = at !== null && at <= last ? at : last, p = pts[mark];
  const say = `${of.averages ? "about " : ""}${show(p.value)}${p.low !== undefined && p.low !== p.high ? `, from ${show(p.low)} to ${show(p.high)}` : ""}`;
  return (
    <div className="trend series" data-testid="series">
      <div className="xs trend-say"><strong>{say}</strong> <span className="muted">{when(p.at)}</span></div>
      <div className="trend-plot">
        <div className="trend-axis xs muted" aria-hidden><span>{short(high)}</span>{high !== low && <span>{short(low)}</span>}</div>
        <div className="trend-area" role="slider" tabIndex={0} aria-label={`${name} over time`} aria-valuemin={0} aria-valuemax={last} aria-valuenow={mark} aria-valuetext={`${when(p.at)}: ${say}`}
          onPointerMove={(e) => setAt(find(e))} onPointerLeave={() => setAt(null)} onBlur={() => setAt(null)} onKeyDown={key}>
          <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden>
            {band && <path d={band} fill="var(--accent)" stroke="var(--accent)" strokeWidth={1} vectorEffect="non-scaling-stroke" opacity={0.3} />}
            <path d={path} fill="none" stroke="var(--accent)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
          </svg>
          {at !== null && <i className="trend-line" style={{ left: `${x(mark)}%` }} />}
          <i className="trend-dot" style={{ left: `${x(mark)}%`, top: `${y(Number(p.value))}%` }} />
        </div>
      </div>
      <div className="row between xs muted"><span>{when(pts[0].at)}</span>{last > 0 && <span>{when(pts[last].at)}</span>}</div>
      {(of.averages || of.left_out > 0) && <p className="xs muted">
        {of.averages && `${num(of.count)} values, drawn as averages with the lowest and highest behind them. `}
        {of.left_out > 0 && `${num(of.left_out)} linked ${of.left_out === 1 ? "record is" : "records are"} left out: no usable date or value.`}</p>}
      <details className="xs"><summary>Show as a table</summary>
        <div style={{ maxHeight: 180, overflow: "auto" }}><table className="data"><thead><tr><th>{of.averages ? "From" : "When"}</th><th className="num">{of.averages ? "Average" : "Value"}</th>{of.averages && <><th className="num">Lowest</th><th className="num">Highest</th></>}</tr></thead>
          <tbody>{pts.map((q, k) => <tr key={k}><td>{when(q.at)}</td><td className="num">{show(q.value)}</td>{of.averages && <><td className="num">{show(q.low)}</td><td className="num">{show(q.high)}</td></>}</tr>).reverse()}</tbody></table></div>
      </details>
    </div>
  );
}
