
// --------------------------------------------------------------------------- signing in on a web page
/** Who signed in. */
export interface Person { readonly name: string; readonly email: string; readonly role: string }

interface Tokens { access: string; refresh: string; until: number }
interface Asking { state: string; verifier: string; returnTo: string }

/** The sign-in of one tab. It is kept in `sessionStorage`, so it outlives a reload and ends with the tab. */
export class PageSignIn {
  private readonly base: string;
  private readonly page: string;
  private readonly returns: string[];
  private begun: Promise<Person | null> | null = null;
  private renewing: Promise<string> | null = null;
  private ending: Promise<void> | null = null;

  constructor(base: string, page: string, returns: string[]) { this.base = base.replace(/\/+$/, ""); this.page = page; this.returns = returns; }

  /** Call it once when the page opens. It finishes a sign-in that comes back from DataGram, and gives who is signed in, or
   * null if nobody is. */
  ready(): Promise<Person | null> {
    this.begun ??= (this.ending ?? Promise.resolve()).catch(() => undefined).then(() => this.begin()).catch((e: unknown) => { this.begun = null; throw e; });
    return this.begun;
  }

  /** Leaves the page and asks the person on DataGram, which sends them back to `returnTo`, one of the registered addresses.
   * Without it that is this page, or the only registered address of this site. */
  async start(returnTo?: string): Promise<void> {
    const here = location.origin + location.pathname, near = this.returns.filter((r) => new URL(r).origin === location.origin);
    const to = returnTo ?? near.find((r) => r === here) ?? (near.length === 1 ? near[0] : undefined);
    if (to === undefined || !this.returns.includes(to)) throw new DataGramError(`${to ?? here} is not a registered address of this page`);
    // What this tab keeps for the way back is not there on another site.
    if (new URL(to).origin !== location.origin) throw new DataGramError(`${to} is on another site. Start the sign-in there`);
    const asking: Asking = { state: random(), verifier: random(), returnTo: to };
    const challenge = coded(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(asking.verifier))));
    this.keep("asking", asking);
    location.assign(`${this.base}/app/connect?${new URLSearchParams({
      response_type: "code", client_id: this.page, redirect_uri: to, state: asking.state, code_challenge: challenge, code_challenge_method: "S256",
    })}`);
  }

  /** The token to ask with now. `DataGram` calls it. */
  readonly token = async (): Promise<string> => {
    const kept = this.kept<Tokens>("tokens");
    if (!kept) throw new DataGramError("Nobody is signed in", 401);
    if (kept.until - Date.now() > 60_000) return kept.access;
    this.renewing ??= this.swap({ grant_type: "refresh_token", refresh_token: kept.refresh }).finally(() => { this.renewing = null; });
    return this.renewing;
  };

  /** Signs out of this page. The person stays signed in to DataGram itself. */
  end(): Promise<void> {
    this.ending ??= this.leave(this.begun).finally(() => { this.ending = null; });
    this.begun = null;
    return this.ending;
  }

  private async leave(begun: Promise<unknown> | null): Promise<void> {
    this.keep("asking", null);
    try {
      await begun?.catch(() => null); // a sign-in that is under way would otherwise be there again afterwards
      if (this.kept("tokens")) await this.ask("sign-out", "POST");
    } finally {
      this.keep("tokens", null);
    }
  }

  private async begin(): Promise<Person | null> {
    const said = new URLSearchParams(location.search), asking = this.kept<Asking>("asking");
    if (asking && said.get("state") === asking.state) {
      this.keep("asking", null);
      const at = new URL(location.href), code = said.get("code");
      for (const part of ["code", "state", "iss", "error", "error_description"]) at.searchParams.delete(part);
      history.replaceState(history.state, "", at); // so that a reload or a bookmark does not send the code again
      if (said.get("iss") !== this.base) throw new DataGramError("The answer did not come from DataGram");
      if (code) await this.swap({ grant_type: "authorization_code", code, redirect_uri: asking.returnTo, code_verifier: asking.verifier });
    }
    if (!this.kept("tokens")) return null;
    try {
      return await this.ask("me", "GET") as Person;
    } catch (e) {
      if (!(e instanceof DataGramError) || e.status !== 401) throw e;
      this.keep("tokens", null);
      return null;
    }
  }

  private async ask(path: string, method: "GET" | "POST"): Promise<unknown> {
    return sent(`${this.base}/api/dg/v1/${path}`, { method, headers: { authorization: `Bearer ${await this.token()}` } });
  }

  private async swap(form: { [part: string]: string }): Promise<string> {
    let got: { access_token: string; refresh_token: string; expires_in: number };
    try {
      got = await sent(`${this.base}/api/dg/oauth/token`, { method: "POST", body: new URLSearchParams({ ...form, client_id: this.page }) }) as typeof got;
    } catch (e) {
      if (!(e instanceof DataGramError) || e.status !== 400) throw e;
      this.keep("tokens", null);
      throw new DataGramError(e.message, 401);
    }
    this.keep("tokens", { access: got.access_token, refresh: got.refresh_token, until: Date.now() + got.expires_in * 1000 } satisfies Tokens);
    return got.access_token;
  }

  private kept<V>(what: string): V | null {
    const text = sessionStorage.getItem(`${this.page}.${what}`);
    return text === null ? null : JSON.parse(text) as V;
  }
  private keep(what: string, value: object | null): void {
    if (value === null) sessionStorage.removeItem(`${this.page}.${what}`);
    else sessionStorage.setItem(`${this.page}.${what}`, JSON.stringify(value));
  }
}

function coded(bytes: Uint8Array): string { return btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""); }
function random(): string { return coded(crypto.getRandomValues(new Uint8Array(32))); }
