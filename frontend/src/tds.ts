// What the pages of TDS recovery share.
export type Kind = "statement" | "books";
export interface Preview {
  filename: string; owner: string; years: string[]; made_on: string | null; lines: number; customers: number; tds: number; unread: string[]; unread_count: number;
  notes: string[]; replaces: { id: string; year: string; source_file: string; lines: number }[];
}

export const KIND: Record<Kind, string> = { statement: "Tax credit statement", books: "TDS in the books" };
export const money = (n: number) => "₹" + n.toLocaleString("en-IN", { maximumFractionDigits: 0 });
export const day = (d: string | null) => (d ? new Date(`${d}T00:00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "–");
export const many = (n: number, one: string, more = one + "s") => `${n.toLocaleString("en-IN")} ${n === 1 ? one : more}`;
/** In a header, since an address is written to logs. */
export const secret = (password: string): Record<string, string> => (password ? { "X-File-Password": encodeURIComponent(password) } : {});
