// Python with the rules of TDS recovery, in the browser. It loads once, and then connects to nothing.
import type { loadPyodide, PyodideAPI } from "pyodide";

declare const __PYTHON__: string;
export interface Ask { id: number; name: string; args: object; data?: ArrayBuffer }
export type Answer = { stage: string } | { ready: true } | { broken: string } | { id: number; json: string };

const say = (a: Answer) => postMessage(a);

async function start(): Promise<(q: Ask) => string> {
  say({ stage: "Loading the program (once, a few megabytes)" });
  const rules = fetch("/app/tds-check/rules.zip").then((r) => {
    if (!r.ok) throw new Error(`The rules could not be loaded (${r.status})`);
    return r.arrayBuffer();
  });
  rules.catch(() => {});  // told below, after Python is there
  const load = (await import(/* @vite-ignore */ `${__PYTHON__}pyodide.mjs`)).loadPyodide as typeof loadPyodide;
  const py: PyodideAPI = await load({ indexURL: __PYTHON__ });
  say({ stage: "Preparing the rules" });
  py.unpackArchive(await rules, "zip", { extractDir: "/rules" });
  py.runPython("import sys; sys.path.insert(0, '/rules')\nimport openpyxl\nfrom dragdata.datagram.tds_check import Check, call\ncheck = Check()");
  const call = py.globals.get("call"), check = py.globals.get("check");
  // Everything is here. The browser allows this program to reach only the server it came from, and from now on it does not do that either.
  Object.assign(self, { fetch: undefined, XMLHttpRequest: undefined, WebSocket: undefined, EventSource: undefined });
  return ({ name, args, data }) => {
    const bytes = data && py.toPy(new Uint8Array(data));
    const copy = bytes?.tobytes, file = copy?.();  // proxies of their own, which would keep the file in memory
    try {
      return call(check, name, JSON.stringify(args), file);
    } finally {
      file?.destroy();
      copy?.destroy();
      bytes?.destroy();
    }
  };
}

const ready = start();
ready.then(() => say({ ready: true }), (e: unknown) => say({ broken: e instanceof Error ? e.message : String(e) }));
onmessage = async ({ data }: MessageEvent<Ask>) => {
  try {
    say({ id: data.id, json: (await ready)(data) });
  } catch {
    say({ id: data.id, json: JSON.stringify({ code: "FAILED", error: "This did not work. The file may be too large for this browser" }) });
  }
};
