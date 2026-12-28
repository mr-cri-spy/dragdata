import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import cytoscape, { type Core, type ElementDefinition } from "cytoscape";
import { Download, Expand, GitBranch, LocateFixed, Maximize2, Route, Table2 } from "lucide-react";
import { API, get, qs, type EdgeView, type NodeView } from "../api";
import { PageHead } from "../components/Shell";
import { Badge, ErrorBox, Loading, TypeChip, useApi, useToast } from "../components/ui";
import { num, typeColor } from "../format";
import { useOnEvents, useSession } from "../state";
import { Value, rank, type Format } from "../values";

interface PathStep {
  from: string; to: string; link: string; evidence_count: number;
  proofs: { file: string; where: string; column: string | null; matched: string | null; snippet: string | null; text: string }[];
}
interface PathInfo { summary: string; steps: PathStep[] }
interface GraphData { nodes: NodeView[]; edges: EdgeView[]; total_objects: number; truncated: boolean; types: { id: string; name: string }[] }
export function conflictCount(c: unknown): number {
  return Array.isArray(c) ? c.length : Number(c) || 0;
}

interface ObjectSummary { object: Omit<NodeView, "conflicts"> & { conflicts: unknown; properties: Record<string, unknown> }; type: { properties: { name: string; format?: Format }[] }; links: { id: string }[]; source_files: { filename: string }[] }

const LAYOUTS: Record<string, cytoscape.LayoutOptions> = {
  Force: { name: "cose", animate: false, nodeRepulsion: () => 9000, idealEdgeLength: () => 70, padding: 30 } as cytoscape.LayoutOptions,
  Concentric: { name: "concentric", animate: false, minNodeSpacing: 18, padding: 30, concentric: (n: cytoscape.NodeSingular) => n.degree(false), levelWidth: () => 2 } as cytoscape.LayoutOptions,
  Hierarchy: { name: "breadthfirst", animate: false, directed: true, spacingFactor: 1.1, padding: 30 } as cytoscape.LayoutOptions,
  Circle: { name: "circle", animate: false, padding: 30 },
  Grid: { name: "grid", animate: false, padding: 30 },
};

function cssVar(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function styles(): cytoscape.StylesheetJson {
  const text = cssVar("--text");
  const line = cssVar("--line-strong");
  const accent = cssVar("--accent");
  const bg = cssVar("--surface-2");
  const prov = cssVar("--prov");
  const warn = cssVar("--warn");
  return [
    { selector: "node", style: {
      "background-color": "data(color)", label: "data(label)", "font-family": "IBM Plex Sans, sans-serif", "font-size": 9,
      color: text, "text-valign": "bottom", "text-margin-y": 4, "text-max-width": "110px", "text-wrap": "ellipsis",
      width: "mapData(degree, 0, 20, 12, 30)", height: "mapData(degree, 0, 20, 12, 30)",
      "border-width": 1.5, "border-color": bg, "text-outline-color": bg, "text-outline-width": 2, "min-zoomed-font-size": 7,
    } },
    { selector: "node[?stub]", style: { "background-opacity": 0.25, "border-color": "data(color)", "border-style": "dashed" } },
    { selector: "node[conflicts > 0]", style: { "border-color": warn, "border-width": 2.5 } },
    { selector: "edge", style: {
      width: 1, "line-color": line, "target-arrow-color": line, "target-arrow-shape": "triangle", "arrow-scale": 0.6,
      "curve-style": "bezier", label: "", "font-size": 8, color: cssVar("--text-2"), "text-rotation": "autorotate",
      "text-outline-color": bg, "text-outline-width": 2,
    } },
    { selector: "edge:selected, edge.hl", style: { label: "data(label)", "line-color": accent, "target-arrow-color": accent, width: 2 } },
    { selector: "node:selected", style: { "border-color": accent, "border-width": 3 } },
    { selector: ".path", style: { "line-color": prov, "target-arrow-color": prov, width: 3, "border-color": prov, "border-width": 3, label: "data(label)" } },
    { selector: ".dim", style: { opacity: 0.18 } },
  ];
}

function toElements(nodes: NodeView[], edges: EdgeView[]): ElementDefinition[] {
  const ids = new Set(nodes.map((n) => n.id));
  return [
    ...nodes.map((n) => ({ group: "nodes" as const, data: { id: n.id, label: n.title || n.key || n.id, color: typeColor(n.type), type: n.type, type_id: n.type_id, stub: n.stub, conflicts: n.conflicts, degree: 0, raw: n } })),
    ...edges.filter((e) => ids.has(e.source) && ids.has(e.target)).map((e) => ({ group: "edges" as const, data: { id: e.id, source: e.source, target: e.target, label: e.label || e.name, evidence: e.evidence } })),
  ];
}

export function GraphPage() {
  const { ws = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const limited = useSession().workspaces.find((w) => w.id === ws)?.limited ?? false;  // sees only some records, as they are now
  const toast = useToast();
  const typesParam = params.get("types") ?? "";
  const focusParam = params.get("focus");
  const [limit, setLimit] = useState(300);
  const [asOf, setAsOf] = useState("");
  const [trueOn, setTrueOn] = useState("");
  const [layout, setLayout] = useState("Force");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<{ kind: "node"; id: string } | { kind: "edge"; data: Record<string, unknown> } | null>(null);
  const [pathStart, setPathStart] = useState<{ id: string; label: string } | null>(null);
  const [pathInfo, setPathInfo] = useState<PathInfo | null>(null);
  const [counts, setCounts] = useState({ nodes: 0, edges: 0 });
  const box = useRef<HTMLDivElement>(null);
  const cy = useRef<Core | null>(null);

  const path = `/workspaces/${ws}/graph${qs({ types: typesParam, limit, as_of: asOf ? new Date(asOf).toISOString() : "", true_on: trueOn })}`;
  const state = useApi<GraphData>(path);
  useOnEvents(state.reload, 3000);
  const [knownTypes, setKnownTypes] = useState<{ id: string; name: string }[]>([]);
  useEffect(() => {
    if (state.data?.types?.length) setKnownTypes((prev) => {
      const m = new Map(prev.map((t) => [t.id, t]));
      state.data!.types.forEach((t) => m.set(t.id, t));
      return [...m.values()];
    });
  }, [state.data]);

  const runLayout = useCallback((name = layout) => {
    const c = cy.current;
    if (!c || !c.nodes().length) return;
    c.nodes().forEach((n) => { n.data("degree", n.degree(false)); });
    c.layout(LAYOUTS[name] ?? LAYOUTS.Force).run();
  }, [layout]);

  const refreshCounts = () => {
    const c = cy.current;
    if (c) setCounts({ nodes: c.nodes().length, edges: c.edges().length });
  };

  // Create Cytoscape once.
  useEffect(() => {
    if (!box.current) return;
    const c = cytoscape({ container: box.current, style: styles(), wheelSensitivity: 0.25, minZoom: 0.1, maxZoom: 3 });
    cy.current = c;
    c.on("tap", "node", (e) => setSelected({ kind: "node", id: e.target.id() }));
    c.on("tap", "edge", (e) => setSelected({ kind: "edge", data: e.target.data() }));
    c.on("tap", (e) => { if (e.target === c) { setSelected(null); c.elements().removeClass("dim hl"); } });
    c.on("dbltap", "node", (e) => expand(e.target.id()));
    const obs = new MutationObserver(() => c.style(styles()));
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => {
      obs.disconnect();
      c.destroy();
      cy.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Load data into the canvas.
  useEffect(() => {
    const c = cy.current;
    if (!c || !state.data) return;
    c.elements().remove();
    c.add(toElements(state.data.nodes, state.data.edges));
    runLayout();
    refreshCounts();
    if (focusParam) setTimeout(() => focusOn(focusParam), 50);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.data]);

  const focusOn = async (id: string) => {
    const c = cy.current;
    if (!c) return;
    let n = c.getElementById(id);
    if (!n.length) {
      await expand(id, true);
      n = c.getElementById(id);
    }
    if (!n.length) return;
    c.elements().unselect();
    n.select();
    c.animate({ center: { eles: n }, zoom: Math.max(c.zoom(), 1.2) }, { duration: matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 250 });
    setSelected({ kind: "node", id });
  };

  const expand = async (id: string, quiet = false) => {
    const c = cy.current;
    if (!c) return;
    try {
      const r = await get<{ center: NodeView; nodes: NodeView[]; edges: EdgeView[] }>(`/workspaces/${ws}/graph/neighbors/${id}?depth=1`);
      const before = c.elements().length;
      const existing = new Set(c.elements().map((e) => e.id()));
      const allNodes = [...r.nodes, r.center].filter(Boolean);
      const add = toElements(allNodes, r.edges).filter((e) => !existing.has(String(e.data.id)));
      // Edges may reference nodes already on the canvas.
      const nodeIds = new Set([...existing, ...allNodes.map((n) => n.id)]);
      const fixed = add.filter((e) => e.group === "nodes" || (nodeIds.has(String(e.data.source)) && nodeIds.has(String(e.data.target))));
      const center = c.getElementById(id);
      const pos = center.length ? center.position() : { x: 0, y: 0 };
      c.add(fixed.map((e) => (e.group === "nodes" ? { ...e, position: { x: pos.x + (Math.random() - 0.5) * 120, y: pos.y + (Math.random() - 0.5) * 120 } } : e)));
      c.nodes().forEach((n) => { n.data("degree", n.degree(false)); });
      const added = c.elements().length - before;
      if (added > 0) c.layout({ ...(LAYOUTS.Force as object), randomize: false, fit: false } as cytoscape.LayoutOptions).run();
      refreshCounts();
      if (!quiet) toast(added ? `Added ${added} neighbouring elements` : "All neighbours are already shown");
    } catch (e) {
      toast((e as Error).message, true);
    }
  };

  const doSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    const term = search.trim().toLowerCase();
    if (!term || !cy.current) return;
    const hit = cy.current.nodes().filter((n) => String(n.data("label")).toLowerCase().includes(term) || String(n.data("raw")?.key ?? "").toLowerCase() === term);
    if (hit.length) return focusOn(hit[0].id());
    try {
      const r = await get<{ items: NodeView[] }>(`/workspaces/${ws}/objects${qs({ q: search.trim(), size: 1 })}`);
      if (r.items[0]) focusOn(r.items[0].id);
      else toast("No object matches that search", true);
    } catch (err) {
      toast((err as Error).message, true);
    }
  };

  const findPath = async (targetId: string) => {
    if (!pathStart || !cy.current) return;
    try {
      const r = await get<{ found: boolean; nodes: NodeView[]; edges: EdgeView[]; steps?: PathStep[] }>(`/workspaces/${ws}/graph/path${qs({ source: pathStart.id, target: targetId })}`);
      const c = cy.current;
      c.elements().removeClass("path dim");
      if (!r.found) {
        setPathInfo({ summary: "No path connects these two objects.", steps: [] });
        return;
      }
      const existing = new Set(c.elements().map((e) => e.id()));
      c.add(toElements(r.nodes, r.edges).filter((e) => !existing.has(String(e.data.id))));
      const ids = new Set([...r.nodes.map((n) => n.id), ...r.edges.map((e) => e.id)]);
      c.elements().forEach((el) => { if (ids.has(el.id())) el.addClass("path"); else el.addClass("dim"); });
      c.animate({ fit: { eles: c.elements(".path"), padding: 60 } }, { duration: 200 });
      setPathInfo({ summary: `${r.edges.length} hop${r.edges.length === 1 ? "" : "s"} from ${r.nodes[0]?.title} to ${r.nodes[r.nodes.length - 1]?.title}. Here is why each link exists.`, steps: r.steps ?? [] });
      refreshCounts();
    } catch (e) {
      toast((e as Error).message, true);
    }
  };

  const toggleType = (id: string) => {
    const shown = typesParam ? typesParam.split(",") : knownTypes.map((t) => t.id);
    const next = shown.includes(id) ? shown.filter((x) => x !== id) : [...shown, id];
    const p = new URLSearchParams(params);
    if (next.length === knownTypes.length || next.length === 0) p.delete("types"); else p.set("types", next.join(","));
    p.delete("focus");
    setParams(p);
  };
  const activeTypes = useMemo(() => new Set(typesParam ? typesParam.split(",") : knownTypes.map((t) => t.id)), [typesParam, knownTypes]);

  return (
    <>
      <PageHead
        title="Knowledge graph"
        sub="Objects and the links between them. Double-click a node to expand its neighbours; select one to inspect it."
        actions={!limited &&
          <>
            <a className="btn" href={`${API}/workspaces/${ws}/graph/export?format=json`} download><Download /> JSON</a>
            <a className="btn" href={`${API}/workspaces/${ws}/graph/export?format=graphml`} download><Download /> GraphML</a>
          </>
        }
      />
      <div className="row wrap" style={{ marginBottom: 12 }}>
        <form onSubmit={doSearch} className="row" role="search">
          <input className="input" style={{ width: 220 }} placeholder="Find and focus an object" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Find an object in the graph" />
          <button className="btn"><LocateFixed /> Focus</button>
        </form>
        <label className="row small muted">Layout
          <select className="input" value={layout} onChange={(e) => { setLayout(e.target.value); runLayout(e.target.value); }} aria-label="Graph layout">
            {Object.keys(LAYOUTS).map((l) => <option key={l}>{l}</option>)}
          </select>
        </label>
        <label className="row small muted">Show up to
          <select className="input" value={limit} onChange={(e) => setLimit(Number(e.target.value))} aria-label="Maximum objects">
            {[100, 300, 600].map((l) => <option key={l} value={l}>{l}</option>)}
          </select>
        </label>
        {!limited && <><label className="row small muted" title="The links that dated files say were true on this day">True on
          <input className="input" type="date" value={trueOn} onChange={(e) => { setTrueOn(e.target.value); setAsOf(""); }} aria-label="Show the links that were true on this day" />
        </label>
        <label className="row small muted" title="What DataGram knew at this time">Known at
          <input className="input" type="datetime-local" value={asOf} onChange={(e) => { setAsOf(e.target.value); setTrueOn(""); }} aria-label="Show the graph as of this time" />
        </label></>}
        {(asOf || trueOn) && <button className="btn sm" onClick={() => { setAsOf(""); setTrueOn(""); }}>Now</button>}
      </div>
      {state.error && <div style={{ marginBottom: 12 }}><ErrorBox error={state.error} onRetry={state.reload} /></div>}
      <div className="graph-layout">
        <div className="graph-canvas-wrap">
          <div ref={box} className="graph-canvas" data-testid="graph-canvas" aria-label="Graph canvas. Use the search box to focus objects; the inspector lists the selected object's details." role="application" />
          <div className="graph-toolbar">
            <span className="badge" style={{ background: "var(--surface)" }}>{num(counts.nodes)} of {num(state.data?.total_objects ?? 0)} objects, {num(counts.edges)} links{state.data?.truncated ? ", truncated" : ""}</span>
            {asOf && <Badge tone="info">Known at {new Date(asOf).toLocaleString()}</Badge>}
            {trueOn && <Badge tone="info">Links true on {trueOn}</Badge>}
            <span className="grow" />
            <button className="btn sm" onClick={() => cy.current?.fit(undefined, 30)} aria-label="Fit graph to view"><Maximize2 size={13} /> Fit</button>
            {pathStart && <button className="btn sm" onClick={() => { setPathStart(null); setPathInfo(null); cy.current?.elements().removeClass("path dim"); }}>Clear path</button>}
          </div>
          {state.loading && !state.data && <div style={{ position: "absolute", inset: 60 }}><Loading /></div>}
          {state.data && state.data.nodes.length === 0 && (
            <div className="empty" style={{ position: "absolute", inset: "30% 10% auto" }}>
              <h3>No objects to show</h3>
              <p>{asOf ? "Nothing existed at that time." : "Upload files, or turn on more types in the legend."}</p>
            </div>
          )}
          {knownTypes.length > 0 && (
            <div className="graph-legend" aria-label="Object types">
              {knownTypes.map((t) => (
                <button key={t.id} aria-pressed={activeTypes.has(t.id)} onClick={() => toggleType(t.id)} title={`Show or hide ${t.name}`}>
                  <TypeChip name={t.name} />
                </button>
              ))}
            </div>
          )}
        </div>
        <aside className="inspector" aria-label="Inspector">
          <Inspector
            ws={ws} limited={limited} selected={selected} pathStart={pathStart} pathInfo={pathInfo}
            onExpand={(id) => expand(id)}
            onPathStart={(id, label) => { setPathStart({ id, label }); setPathInfo({ summary: `Start: ${label}. Now select a target object.`, steps: [] }); }}
            onPathTo={findPath}
          />
        </aside>
      </div>
    </>
  );
}

function Inspector({ ws, limited, selected, pathStart, pathInfo, onExpand, onPathStart, onPathTo }: {
  ws: string; limited: boolean; selected: { kind: "node"; id: string } | { kind: "edge"; data: Record<string, unknown> } | null;
  pathStart: { id: string; label: string } | null; pathInfo: PathInfo | null;
  onExpand: (id: string) => void; onPathStart: (id: string, label: string) => void; onPathTo: (id: string) => void;
}) {
  const nodeId = selected?.kind === "node" ? selected.id : null;
  const detail = useApi<ObjectSummary>(nodeId ? `/workspaces/${ws}/objects/${nodeId}` : null, [nodeId]);
  const formatOf = (property: string) => detail.data?.type.properties.find((p) => p.name === property)?.format;
  return (
    <>
      <div className="panel-head"><h2>Inspector</h2></div>
      {pathInfo && <PathExplanation info={pathInfo} />}
      {!selected && (
        <div className="panel-body">
          <p className="small muted">Select a node or link. Double-click a node to load its neighbours. Turn types on and off in the legend.</p>
        </div>
      )}
      {selected?.kind === "edge" && (
        <div className="panel-body">
          <dl className="kv">
            <dt>Link</dt><dd>{String(selected.data.label)}</dd>
            <dt>Evidence</dt><dd>{String(selected.data.evidence ?? 0)} assertion(s)</dd>
          </dl>
        </div>
      )}
      {nodeId && (
        detail.error ? <div className="panel-body"><ErrorBox error={detail.error} /></div> : !detail.data ? <Loading rows={5} /> : (
          <div className="panel-body stack">
            <div>
              <TypeChip name={detail.data.object.type} />
              <h3 style={{ marginTop: 4 }}>{detail.data.object.title}</h3>
              {detail.data.object.key && <div className="mono xs faint">{detail.data.object.key}</div>}
              <div className="row wrap" style={{ marginTop: 6 }}>
                {detail.data.object.stub && <Badge>Referenced only</Badge>}
                {conflictCount(detail.data.object.conflicts) > 0 && <Badge tone="warn">{conflictCount(detail.data.object.conflicts)} conflict(s)</Badge>}
                <Badge tone="prov">{detail.data.source_files.length} source file(s)</Badge>
              </div>
            </div>
            <dl className="kv">
              {Object.entries(detail.data.object.properties ?? {}).sort(([a], [b]) => rank(formatOf(a)) - rank(formatOf(b))).slice(0, 12).map(([k, v]) => (
                <div key={k} style={{ display: "contents" }}><dt>{k}</dt><dd><Value v={v} f={formatOf(k)} /></dd></div>
              ))}
            </dl>
            <div className="row wrap">
              <Link className="btn sm primary" to={`/w/${ws}/objects/${nodeId}`}><Table2 size={13} /> Details</Link>
              {!limited && <Link className="btn sm" to={`/w/${ws}/lineage/${nodeId}`}><GitBranch size={13} /> Lineage</Link>}
              <button className="btn sm" onClick={() => onExpand(nodeId)}><Expand size={13} /> Expand</button>
            </div>
            {!limited && <div className="row wrap">
              {!pathStart || pathStart.id === nodeId ? (
                <button className="btn sm ghost" onClick={() => onPathStart(nodeId, detail.data!.object.title)}><Route size={13} /> Path from here</button>
              ) : (
                <button className="btn sm" onClick={() => onPathTo(nodeId)}><Route size={13} /> Shortest path from {pathStart.label}</button>
              )}
            </div>}
          </div>
        )
      )}
    </>
  );
}

function PathExplanation({ info }: { info: PathInfo }) {
  return (
    <div className="panel-body path-why" style={{ borderBottom: "1px solid var(--line)" }}>
      <p className="small"><Route size={13} /> {info.summary}</p>
      {info.steps.length > 0 && (
        <ol className="path-steps" data-testid="path-steps">
          {info.steps.map((s, i) => (
            <li key={i}>
              <div className="small"><strong>{s.from}</strong> <span className="muted">{s.link}</span> <strong>{s.to}</strong></div>
              {s.proofs.map((p, j) => (
                <div key={j} className="xs path-proof">
                  {p.text}
                  {p.snippet && <blockquote className="xs muted">{p.snippet}</blockquote>}
                </div>
              ))}
              {s.evidence_count > s.proofs.length && (
                <div className="xs faint">and {s.evidence_count - s.proofs.length} more source record(s)</div>
              )}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
