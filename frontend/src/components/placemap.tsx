/** Places, areas and lines on an outline of the world. The outline comes with the app, so what is looked at is told to no map service. */
import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { Maximize2, Minus, Plus } from "lucide-react";
import { num, shapeOf, show } from "../format";

/** `at` is a place, or an area or line as the server keeps it. */
export interface Mark { at: string; count: number; other?: number; pick?: () => void }
interface View { x: number; y: number; w: number }  // the middle, and how wide, in degrees. y grows to the south
const RATIO = 0.62, W = 480, H = W * RATIO, SMALLEST = 0.002;
// Not Math.min(...all): areas can have more corners than a call takes arguments.
const low = (all: number[]) => all.reduce((a, b) => Math.min(a, b)), high = (all: number[]) => all.reduce((a, b) => Math.max(a, b));
const clamp = (v: number, a: number, b: number) => Math.min(b, Math.max(a, v));
const kept = (v: View): View => ({ w: clamp(v.w, SMALLEST, 360), x: clamp(v.x, -180, 180), y: clamp(v.y, -90, 90) });

let land: Promise<string> | null = null;
/** Natural Earth, 1:50 million, in twentieths of a degree. Coasts only: where borders run is not for a map of records to say. */
const outline = () => (land ??= import("../land.json").then((m) => m.default.land).catch(() => { land = null; return ""; }));

/** What holds all marks, with some room around them. A degree of longitude is drawn as wide as one of latitude in the middle. */
function around(at: [number, number][]): View {
  if (at.length === 0) return { x: 0, y: 0, w: 360 };
  const [ys, xs] = [at.map(([lat]) => -lat), at.map(([, lon]) => lon)];
  const [x0, x1, y0, y1] = [low(xs), high(xs), low(ys), high(ys)];
  const y = (y0 + y1) / 2;
  return kept({ x: (x0 + x1) / 2, y, w: Math.max((x1 - x0) * 1.35, ((y1 - y0) * 1.35) / RATIO / Math.cos((y * Math.PI) / 180), 0.05) });
}

const wide = (at: [number, number][]) => {
  let [s, n, w, e] = [90, -90, 180, -180];
  for (const [lat, lon] of at) { s = Math.min(s, lat); n = Math.max(n, lat); w = Math.min(w, lon); e = Math.max(e, lon); }
  return at.length === 1 ? 0 : (n - s) * (e - w);
};

const STEPS = [0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000];

export function PlaceMap({ marks, onView }: { marks: Mark[]; onView?: (corners: string) => void }) {
  const all = marks.map((m) => m.at).sort().join(";");  // the same places in another order are the same places
  // Each mark with its corners. The largest areas come first, so that a small one inside another can be clicked.
  const drawn = useMemo(() => marks.map((m) => { const s = shapeOf(m.at); return { m, s, at: s ? s.lines.flat() : [m.at.split(",").map(Number) as [number, number]] }; })
    .sort((a, b) => wide(b.at) - wide(a.at)), [marks]);
  const points = drawn.flatMap((d) => d.at);
  const [view, setView] = useState<View>(() => around(points));
  const [path, setPath] = useState("");
  const drag = useRef<{ x: number; y: number; from: View; sx: number; sy: number; moved: boolean } | null>(null), box = useRef<SVGSVGElement>(null);
  useEffect(() => { let on = true; void outline().then((d) => { if (on) setPath(d); }); return () => { on = false; }; }, []);
  // Only new places move the map: it stays where somebody put it when the page is drawn again.
  useEffect(() => { setView(around(points)); }, [all]);  // eslint-disable-line react-hooks/exhaustive-deps
  const sx = W / view.w, sy = sx / Math.max(Math.cos((view.y * Math.PI) / 180), 0.2);
  const X = (lon: number) => (lon - view.x) * sx + W / 2, Y = (lat: number) => (-lat - view.y) * sy + H / 2;
  const top = Math.max(1, ...marks.map((m) => m.count + (m.other ?? 0)));
  const zoom = (by: number) => setView((v) => kept({ ...v, w: v.w * by }));
  const size = () => box.current?.getBoundingClientRect().width || W;
  const down = (e: PointerEvent) => { drag.current = { x: e.clientX, y: e.clientY, from: view, sx, sy, moved: false }; };
  const move = (e: PointerEvent<SVGSVGElement>) => {
    const d = drag.current;
    if (!d || !e.buttons) return;
    const by = W / size(), [dx, dy] = [(e.clientX - d.x) * by, (e.clientY - d.y) * by];
    if (!d.moved && Math.hypot(dx, dy) < 4) return;
    if (!d.moved) e.currentTarget.setPointerCapture(e.pointerId);
    d.moved = true;
    setView(kept({ ...d.from, x: d.from.x - dx / d.sx, y: d.from.y - dy / d.sy }));
  };
  // Places have six digits. Rounded outwards, so that a mark on the edge stays in.
  const out = (v: number, to: number, end: number) => +clamp((to < 0 ? Math.floor(v * 1e6) : Math.ceil(v * 1e6)) / 1e6, -end, end).toFixed(6);
  const corner = (lat: number, lon: number, to: number) => `${out(lat, to, 90)}, ${out(lon, to, 180)}`;
  const corners = `${corner(-(view.y + H / 2 / sy), view.x - view.w / 2, -1)} to ${corner(-(view.y - H / 2 / sy), view.x + view.w / 2, 1)}`;
  const km = STEPS.filter((s) => s <= (view.w * 111.2 * (sx / sy)) / 4).pop() ?? STEPS[0], long = (km / 111.2) * sy;
  return (
    <div className="placemap">
      <svg ref={box} viewBox={`0 0 ${W} ${H}`} role="group" aria-label={`Map with ${marks.length} ${marks.length === 1 ? "mark" : "marks"}`} onPointerDown={down} onPointerMove={move} onPointerUp={() => { setTimeout(() => { drag.current = null; }); }}>
        <path className="land" d={path} transform={`translate(${W / 2 - view.x * sx} ${H / 2 - view.y * sy}) scale(${sx / 20} ${sy / 20})`} vectorEffect="non-scaling-stroke" />
        {drawn.map(({ m, s, at }) => {
          const here = m.count > 0, name = s ? show(m.at) : m.at;
          const words = m.pick ? `${name}: ${num(m.count)}${m.other === undefined ? "" : `, and ${num(m.other)} of the others`}` : name;
          const act = m.pick && { role: "button", tabIndex: here ? 0 : -1, "aria-disabled": !here, "aria-label": `${words}. Show only these`,
            onClick: () => { if (here && !drag.current?.moved) m.pick!(); }, onKeyDown: (e: KeyboardEvent) => { if (here && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); m.pick!(); } } };
          const look = `${here ? "" : "other"}${m.pick ? "" : " still"}${s && !s.filled ? " line" : ""}`.trim();
          return s ? <path key={m.at} className={`shape ${look}`} fillRule="evenodd" d={s.lines.map((l) => `M${l.map(([lat, lon]) => `${X(lon).toFixed(1)} ${Y(lat).toFixed(1)}`).join("L")}${s.filled ? "Z" : ""}`).join("")} {...act}><title>{words}</title></path>
            : <circle key={m.at} className={look} cx={X(at[0][1])} cy={Y(at[0][0])} r={5 + 13 * Math.sqrt((m.count + (m.other ?? 0)) / top) * (top > 1 ? 1 : 0)} {...act}><title>{words}</title></circle>;
        })}
        <g className="scale" transform={`translate(12 ${H - 12})`}><path d={`M0-5V0H${long}V-5`} /><text x={long + 6} y={1}>{km < 1 ? `${km * 1000} m` : `${num(km)} km`}</text></g>
      </svg>
      <div className="row wrap">
        <button type="button" className="btn sm icon" aria-label="Closer" onClick={() => zoom(0.5)}><Plus size={13} /></button>
        <button type="button" className="btn sm icon" aria-label="Further away" onClick={() => zoom(2)}><Minus size={13} /></button>
        <button type="button" className="btn sm icon" aria-label="All marks" onClick={() => setView(around(points))}><Maximize2 size={13} /></button>
        {onView && <button type="button" className="btn sm" onClick={() => onView(corners)}>Only what is on this map</button>}
      </div>
    </div>
  );
}
