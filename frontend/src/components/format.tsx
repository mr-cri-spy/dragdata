/** Choosing how the values of a property are shown, and where the property stands on the page of a record. */
import { Plus, X } from "lucide-react";
import { useState } from "react";
import { useParams } from "react-router-dom";
import { put } from "../api";
import { formatted, Value, type Color, type ColorOp, type Format, type Style } from "../values";
import { Field, Modal, useAction } from "./ui";

const NUMBERS = ["integer", "decimal", "number", "currency"], DATES = ["date", "datetime"];
const NUMBER_STYLES: [Style, string][] = [["number", "With separators, 1,234.5"], ["plain", "Without separators, for years and codes"], ["currency", "Money"], ["percent", "Percent, 18 is shown as 18%"], ["ratio", "Percent, 0.18 is shown as 18%"]];
const DATE_STYLES: [Style, string][] = [["day", "Day, 1 Apr 2026"], ["weekday", "Day in full, Wednesday, 1 April 2026"], ["month", "Month, April 2026"], ["ago", "How long ago or until then"]];
const OPS: Record<ColorOp, string> = { is: "is", contains: "contains", starts: "starts with", below: "is below", above: "is above", past: "is before today", within: "is from today on, within days", empty: "is empty", always: "is anything else" };
const COLORS: Color["color"][] = ["red", "amber", "green", "blue", "grey"];
const bare = (o: ColorOp) => o === "past" || o === "empty" || o === "always";
const COMMON = ["INR", "USD", "EUR", "GBP", "AED", "SGD", "AUD", "CAD", "JPY"];
const PLACES = { "": "In between", first: "First", last: "At the end, under More" } as const;

export function FormatProperty({ type, property, shared, onClose, onSaved }: { type: { id: string; name: string }; property: { name: string; type: string; format?: Format }; shared: boolean; onClose: () => void; onSaved: () => void }) {
  const { ws = "" } = useParams();
  const [f, setF] = useState<Format>(property.format ?? {});
  const { run, busy } = useAction();
  const number = NUMBERS.includes(property.type), date = DATES.includes(property.type);
  const money = f.style === "currency", percent = f.style === "percent" || f.style === "ratio";
  const code = (f.currency ?? "").toUpperCase(), wrong = money && !/^[A-Z]{3}$/.test(code);
  const colors = f.colors ?? [], ops = (Object.keys(OPS) as ColorOp[]).filter((o) => o === "below" || o === "above" ? number : o === "past" || o === "within" ? date : true);
  const setColor = (i: number, c: Partial<Color> | null) => setF({ ...f, colors: c ? colors.map((x, n) => (n === i ? { ...x, ...c } : x)) : colors.filter((_, n) => n !== i) });
  const open = colors.some((c) => !bare(c.op) && !c.value.trim() || (c.op === "below" || c.op === "above") && !/^-?\d{1,15}(\.\d{1,6})?$/.test(c.value.trim()) || c.op === "within" && !(/^\d+$/.test(c.value.trim()) && Number(c.value) <= 3650));
  const pick = (style: string) => setF({ place: f.place, colors: f.colors, ...(style ? { style: style as Style } : {}), ...(number && style ? { decimals: f.decimals, compact: f.compact } : {}), ...(style === "currency" ? { currency: "INR" } : style === "number" || style === "plain" ? { unit: f.unit } : {}) });
  const sample = date ? (property.type === "date" ? new Date().toISOString().slice(0, 10) : new Date().toISOString().slice(0, 16)) : f.style === "ratio" ? "0.1825" : f.style === "percent" ? "18.25" : property.type === "integer" ? "1234567" : "1234567.5";
  const said = wrong ? null : formatted(sample, { ...f, currency: code });
  const save = () => run(() => put(`/workspaces/${ws}/ontology/types/${type.id}/format`, {
    property: property.name, style: f.style ?? null, currency: money ? code : null, decimals: f.decimals ?? null, compact: !!f.compact, unit: f.unit?.trim() ?? "", place: f.place ?? null, colors,
  }), "Saved").then((r) => { if (r) { onClose(); onSaved(); } });
  return (
    <Modal title={`How ${property.name} is shown`} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" disabled={busy || wrong || open} onClick={save}>Save</button>
    </>}>
      {(number || date) && <Field label="Shown as"><select className="input" value={f.style ?? ""} onChange={(e) => pick(e.target.value)}>
        <option value="">As it is in the file</option>{(number ? NUMBER_STYLES : DATE_STYLES).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>}
      {money && <Field label="Currency code"><input className="input" list="currencies" maxLength={3} value={f.currency ?? ""} onChange={(e) => setF({ ...f, currency: e.target.value.toUpperCase() })} /><datalist id="currencies">{COMMON.map((c) => <option key={c} value={c} />)}</datalist></Field>}
      {number && f.style && <Field label="Decimals"><select className="input" value={f.decimals ?? ""} onChange={(e) => setF({ ...f, decimals: e.target.value === "" ? undefined : Number(e.target.value) })}>
        <option value="">{f.compact ? "Up to one" : money ? "As usual for the currency" : "As many as the value has"}</option>{[0, 1, 2, 3, 4, 5, 6].map((n) => <option key={n}>{n}</option>)}</select></Field>}
      {number && f.style && !money && !percent && <Field label="Unit after the number (optional)"><input className="input" maxLength={20} placeholder="kg" value={f.unit ?? ""} onChange={(e) => setF({ ...f, unit: e.target.value })} /></Field>}
      {number && f.style && <label className="row small"><input type="checkbox" checked={!!f.compact} onChange={(e) => setF({ ...f, compact: e.target.checked })} /> Short, such as 1.2M</label>}
      <Field label="Place on the page of a record"><select className="input" value={f.place ?? ""} onChange={(e) => setF({ ...f, place: (e.target.value || undefined) as Format["place"] })}>{Object.entries(PLACES).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>
      <div className="field"><span>Colours, the first that fits is used</span>
        {colors.map((c, i) => <div className="row" key={i} data-testid="color-rule" style={{ marginBottom: 6 }}>
          <select className="input" aria-label="Colour" style={{ width: 90 }} value={c.color} onChange={(e) => setColor(i, { color: e.target.value as Color["color"] })}>{COLORS.map((x) => <option key={x}>{x}</option>)}</select>
          <select className="input" aria-label="When it" value={c.op} onChange={(e) => { const op = e.target.value as ColorOp; setColor(i, { op, ...(bare(op) ? { value: "" } : {}) }); }}>{ops.map((o) => <option key={o} value={o}>{OPS[o]}</option>)}</select>
          {!bare(c.op) && <input className="input" aria-label="Value" maxLength={200} value={c.value} onChange={(e) => setColor(i, { value: e.target.value })} />}
          {!bare(c.op) && c.value.trim() && c.op !== "within" && <Value v={c.value.trim()} f={{ ...f, currency: code, style: wrong ? undefined : f.style, colors: [{ op: "always", value: "", color: c.color }] }} />}
          <button type="button" className="btn sm" aria-label="Remove this colour" onClick={() => setColor(i, null)}><X size={13} /></button>
        </div>)}
        {colors.length < 20 && <button type="button" className="btn sm" onClick={() => setF({ ...f, colors: [...colors, { op: number ? "below" : date ? "past" : "is", value: "", color: "red" }] })}><Plus size={13} /> Add a colour</button>}
      </div>
      {said && <p className="small" data-testid="format-sample"><span className="muted">{sample} is shown as</span> <strong>{said}</strong></p>}
      <p className="xs muted">Only what people see changes. Values, filters, metrics, exports and agents keep the value from the file.{shared && " This property is shared, so every type that has it is shown the same way."}</p>
    </Modal>
  );
}
