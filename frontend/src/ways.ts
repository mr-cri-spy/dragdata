/** One way to follow a link from an object type. `value` is "<link type id>:<direction>". */
export interface Way<T> { value: string; other: T; label: string }
interface Link { id: string; name: string; source_type_id: string; target_type_id: string; status: string }

export const waysFrom = <T extends { id: string; name: string }>(from: { id: string } | undefined, types: T[], links: Link[]): Way<T>[] =>
  !from ? [] : links.filter((l) => l.status !== "rejected").flatMap((l) => (["out", "in"] as const).flatMap((dir) => {
    const [mine, far] = dir === "out" ? [l.source_type_id, l.target_type_id] : [l.target_type_id, l.source_type_id];
    const other = types.find((t) => t.id === far);
    return mine === from.id && other ? [{ value: `${l.id}:${dir}`, other, label: `${other.name}, by “${l.name}”${mine === far ? (dir === "out" ? " (from this one)" : " (to this one)") : ""}` }] : [];
  }));
