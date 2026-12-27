import { useEffect, useState } from "react";
import type { NodeView } from "../api";
import type { ActionType, Parameter } from "./actions";
import type { Condition } from "./conditions";
import { TypeChip, useApi } from "./ui";

type Values = Record<string, unknown>;
interface Form { asked: string[]; start: Values }

const parts = (a: ActionType): Condition[] => a.parameters.flatMap((p) => [...(p.asked_if ?? []), ...(p.only ?? [])]);
/** Whether what is asked for, or can be chosen, depends on the record itself. Then the form is not the same for several records. */
export const varies = (a: ActionType) => a.parameters.some((p) => p.asked_if?.some((c) => c.property || c.with_property) || p.only?.some((c) => c.with_property));

/** `value`, once it has stayed the same for a moment. */
function useSettled(value: string, ms: number) {
  const [settled, setSettled] = useState(value);
  useEffect(() => { const t = setTimeout(() => setSettled(value), ms); return () => clearTimeout(t); }, [value, ms]);
  return settled;
}

/**
 * Which inputs to show and send, by the server's own rules. `values` holds what the person touched. What an input starts
 * with is used until then, and one that is not asked for is left out of `sent`. Not `ready` while that is being worked out.
 * `forRule`: a rule will ask, so what depends on who asks does not hold.
 */
export function useForm(ws: string, action: ActionType | undefined, oid: string | undefined, values: Values, forRule = false) {
  const adapts = !!action?.parameters.some((p) => p.asked_if?.length || p.start);
  const [form, setForm] = useState<{ of: string; is: Form }>();
  const known = form && form.of === action?.name ? form.is : undefined;
  const filled: Values = { ...known?.start, ...values };
  // Only what an input can depend on is asked about, so typing in the others asks nothing.
  const names = new Set((action ? parts(action) : []).flatMap((c) => [c.parameter, c.with_parameter]));
  const deciding = Object.fromEntries((action?.parameters ?? []).filter((p) => names.has(p.name) && filled[p.name] !== undefined).map((p) => [p.name, filled[p.name]]));
  const wanted = JSON.stringify({ object_id: oid ?? null, parameters: deciding, ...(forRule ? { for_rule: true } : {}) });
  const body = useSettled(wanted, 250);
  const state = useApi<Form>(adapts ? `/workspaces/${ws}/action-types/${action!.name}/form` : null, [], body);
  useEffect(() => { if (state.data && action) setForm({ of: action.name, is: state.data }); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [state.data]);
  const asked = (action?.parameters ?? []).filter((p) => !adapts || known?.asked.includes(p.name));
  const sent = Object.fromEntries(asked.filter((p) => filled[p.name] !== undefined).map((p) => [p.name, filled[p.name]]));
  return { asked, sent, deciding, ready: !adapts || (!!known && !state.loading && state.answers === wanted), error: state.error,
    missing: asked.filter((p) => p.required && filled[p.name] === undefined) };
}

/** Choose a record from those that fit. The list follows the inputs that it depends on. */
export function PickFitting({ ws, oid, action, p, parameters, label, onPick }: { ws: string; oid?: string; action: string; p: Parameter; parameters: Values; label: string; onPick: (n: NodeView) => void }) {
  const [q, setQ] = useState("");
  const wanted = JSON.stringify({ object_id: oid ?? null, parameters, parameter: p.name, q });
  const state = useApi<{ items: NodeView[]; more: boolean }>(`/workspaces/${ws}/action-types/${action}/choices`, [], useSettled(wanted, 300));
  const current = state.answers === wanted && !state.loading;
  return (
    <div className="stack tight" data-testid="fitting">
      <input className="input" placeholder={label} aria-label={label} value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") e.preventDefault(); }} />
      {state.error && !state.loading ? <p className="small" style={{ color: "var(--bad)" }}>{state.error}</p>
        : !current || !state.data ? <p className="small muted">Looking for records that fit…</p>
        : state.data.items.length === 0 ? <p className="small muted">{state.data.more ? "None found yet. Search by name." : "No record fits."}</p> : (
          <div className="stack tight" style={{ maxHeight: 240, overflow: "auto" }}>
            {state.data.items.map((n) => (
              <button type="button" key={n.id} className="btn" style={{ justifyContent: "space-between" }} onClick={() => onPick(n)}>
                <span className="truncate">{n.title}</span><TypeChip name={n.type} />
              </button>
            ))}
            {state.data.more && <span className="small muted">There are more. Search to find the others.</span>}
          </div>
        )}
    </div>
  );
}
