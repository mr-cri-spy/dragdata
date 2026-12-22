import { useState } from "react";
import { Link } from "react-router-dom";
import { show } from "../format";
import { Async, Badge, Empty, Field, SourceChip, useApi } from "./ui";

interface Ref { id: string; title: string; type: string }
interface Period { from: string | null; to: string | null; state: "true" | "past" | "future"; values: Record<string, unknown>; links: Ref[]; filename: string | null; location: unknown }
interface OnDay { date: string; values: Record<string, { value: unknown; dated: boolean; filename: string | null; location: unknown }>; links: (Ref & { dated: boolean; direction: "in" | "out" })[] }
export interface Timeline { today: string; periods: Period[]; on?: OnDay }

const STATE = { true: ["ok", "true now"], past: ["", "past"], future: ["info", "not yet"] } as const;

/** The dated rows about an object, and what was true on a day the reader picks. */
export function OverTime({ ws, oid, periods }: { ws: string; oid: string; periods: Period[] }) {
  const [on, setOn] = useState("");
  const then = useApi<Timeline>(on ? `/workspaces/${ws}/objects/${oid}/timeline?on=${on}` : null, [on, oid]);
  const link = (l: Ref) => <Link key={l.id} to={`/w/${ws}/objects/${l.id}`}>{l.title}</Link>;
  return (
    <div className="stack">
      <div className="panel">
        <div className="panel-head"><h2>What was true on a date</h2></div>
        <div className="panel-body stack">
          <Field label="Date"><input className="input" type="date" style={{ maxWidth: 200 }} value={on} onChange={(e) => setOn(e.target.value)} /></Field>
          {on && <Async state={then}>{(d) => {
            const day = d.on;
            if (!day) return null;
            const values = Object.entries(day.values);
            if (!values.length && !day.links.length) return <Empty title="No file says what was true that day" />;
            return (
              <div className="table-wrap"><table className="data" data-testid="on-day"><tbody>
                {values.map(([k, v]) => <tr key={k}><td>{k}</td><td style={{ fontWeight: 500 }}>{show(v.value)}</td><td>{v.dated ? <Badge tone="ok">dated</Badge> : <Badge>no date given</Badge>}</td><td>{v.filename ? <SourceChip filename={v.filename} location={v.location} /> : <span className="small">manual</span>}</td></tr>)}
                {day.links.map((l) => <tr key={l.id + l.direction}><td>{l.type}</td><td>{link(l)}</td><td>{l.dated ? <Badge tone="ok">dated</Badge> : <Badge>no date given</Badge>}</td><td /></tr>)}
              </tbody></table></div>
            );
          }}</Async>}
          <p className="small muted" style={{ margin: 0 }}>"No date given" marks a value from a source without dates. It may not have been true that day.</p>
        </div>
      </div>
      <div className="panel">
        <div className="panel-head"><h2>Periods</h2></div>
        <div className="table-wrap"><table className="data">
          <thead><tr><th>From</th><th>Until</th><th>Values</th><th>State</th><th>Source</th></tr></thead>
          <tbody>
            {periods.map((p, i) => (
              <tr key={i} data-testid="period">
                <td className="nowrap">{p.from ?? "always"}</td><td className="nowrap">{p.to ?? "no end given"}</td>
                <td>{Object.entries(p.values).filter(([, v]) => v !== null).map(([k, v]) => <div key={k}><span className="muted small">{k}</span> {show(v)}</div>)}
                  {p.links.map((l) => <div key={l.id}><span className="muted small">{l.type}</span> {link(l)}</div>)}</td>
                <td><Badge tone={STATE[p.state][0]}>{STATE[p.state][1]}</Badge></td>
                <td>{p.filename && <SourceChip filename={p.filename} location={p.location} />}</td>
              </tr>
            ))}
          </tbody>
        </table></div>
      </div>
    </div>
  );
}
