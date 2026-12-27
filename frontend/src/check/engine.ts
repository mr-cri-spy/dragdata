// Asks the program in the worker, as if it were a server.
import type { Answer, Ask } from "./tds-check-worker";

export class CheckError extends Error {
  constructor(public code: string, message: string) {
    super(message);
  }
}
export type Status = { state: "loading"; said: string } | { state: "ready" } | { state: "broken"; said: string };

const MAX_BYTES = 25 * 1024 * 1024;  // as in the rules, which check it too
const TOO_LONG = 120_000;

export class Engine {
  private worker: Worker;
  private next = 1;
  private open = new Map<number, { done: (v: unknown) => void; failed: (e: Error) => void }>();

  constructor(onStatus: (s: Status) => void) {
    this.worker = new Worker(new URL("./tds-check-worker.ts", import.meta.url), { type: "module" });
    const slow = setTimeout(() => onStatus({ state: "broken", said: "Loading takes too long. Check the internet connection" }), TOO_LONG);
    const broken = (said: string) => {
      clearTimeout(slow);
      onStatus({ state: "broken", said });
      for (const w of this.open.values()) w.failed(new CheckError("FAILED", said));
      this.open.clear();
    };
    this.worker.onerror = (e) => broken(e.message || "The program could not start in this browser");
    this.worker.onmessage = ({ data }: MessageEvent<Answer>) => {
      if ("stage" in data) onStatus({ state: "loading", said: data.stage });
      else if ("ready" in data) {
        clearTimeout(slow);
        onStatus({ state: "ready" });
      } else if ("broken" in data) broken(data.broken);
      else {
        const waiting = this.open.get(data.id);
        this.open.delete(data.id);
        let got: { value: unknown } | { code: string; error: string };
        try {
          got = JSON.parse(data.json);
        } catch {
          got = { code: "FAILED", error: "The answer could not be read" };
        }
        if ("error" in got) waiting?.failed(new CheckError(got.code, got.error));
        else waiting?.done(got.value);
      }
    };
  }

  async ask<T>(name: string, args: object = {}, file?: File): Promise<T> {
    if (file && file.size > MAX_BYTES) throw new CheckError("RESOURCE_LIMIT", "The file is larger than 25 MB");
    const data = await file?.arrayBuffer();
    return new Promise<T>((done, failed) => {
      const id = this.next++;
      this.open.set(id, { done: done as (v: unknown) => void, failed });
      this.worker.postMessage({ id, name, args, data } satisfies Ask, data ? [data] : []);
    });
  }

  stop() {
    this.worker.terminate();
  }
}
