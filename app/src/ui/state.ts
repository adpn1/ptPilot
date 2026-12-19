import type { Answer, Bridge, Group, Layout, Overrides, Preview, Result, Row, Settings, Snippet, Status, Word } from "../types";

declare global { interface Window { pilot: Bridge } }
export const api = window.pilot;

export type Screen = "home" | "list" | "card" | "work" | "done" | "oops" | "settings";
export interface Sheet { title: string; text: string; yes: string; act: () => void; icon?: string }
export interface Edits { overrides: Overrides; layout: Layout }

export const S = {
  screen: "home" as Screen,
  status: { state: "offline" } as Status,
  settings: null as Settings | null,
  words: [] as Word[],                 // the built-in ones, for the settings page
  song: null as Preview | null,        // what the list shows
  overrides: {} as Overrides,
  layout: {} as Layout,                // this song only: folder order, colors, track order
  past: [] as Edits[],                 // for undoing edits in the list
  view: "after" as "before" | "after",
  build: { name: "", place: "" },      // for a new song from stems
  card: { queue: [] as string[], at: 0, group: null as Group | null, snippet: undefined as Snippet | null | undefined, remember: false, learn: null as string | null },
  work: { title: "", what: "", part: 0 as number | null }, // part null: no telling how far
  dialog: null as string | null,       // a window Pro Tools wants answered
  result: null as Result | null,
  error: null as { text: string; log: boolean; undo: boolean } | null,
  sheet: null as Sheet | null,
  how: false,                          // the "how it works" sheet
  subs: null as string | null,         // the group whose sub-preferences are open in House rules
  busy: "",                            // a short wait, shown on the button
  version: "", demo: false, find: "",
};

export const groupOf = (id: string) => S.settings?.groups.find((g) => g.id === id);
/** The groups in this song's order. */
export function ordered(): Group[] {
  const at = S.layout.groups ?? [], rank = (g: Group) => (at.includes(g.id) ? at.indexOf(g.id) : at.length);
  return [...S.settings!.groups].sort((a, b) => rank(a) - rank(b));
}
/** A group's color in this song. "unsorted" is Other. */
export const tintOf = (id: string) => S.layout.colors?.[id]
  ?? (id === "unsorted" ? S.settings!.other_color : id === "mix" ? S.settings!.mix_color : groupOf(id)?.color ?? "#8a8a8a");
export const trackName = () => S.card.queue[S.card.at];
export const rowOf = (name: string): Row | undefined => S.song?.plan?.rows.find((r) => r.name === name);

/** Ask the helper. A failure turns into a thrown Problem, so callers read straight down. */
export class Problem extends Error { constructor(public code: string, text: string) { super(text); } }
export async function ask<T>(what: string, args?: object): Promise<T> {
  const a: Answer<T> = await api.ask<T>(what, args);
  if (a.ok) return a.result;
  throw new Problem(a.error.code, a.error.text);
}

/** Pro Tools' 69 track colors (GetColorPalette, verified live; tests/fixtures/GetColorPalette.json). It has no gray. */
const PALETTE = ["#2C00FC","#5600FC","#8800FC","#BF00FC","#BE00C0","#BD0088","#BD0054","#BC000D","#BD1E0D","#BD520E","#BE8911","#C0C514","#89C511","#57C610","#2EC60F","#1CC60E","#1EC654","#20C488","#23C3C1","#27C1FD","#2184FC","#1C4AFC","#1900FC","#1E00A3","#3700A3","#5500A3","#7400A4","#7C0089","#7B0066","#7A0046","#7A000B","#7A120B","#7A310C","#7B510D","#898010","#66800E","#48800D","#2D800C","#18800C","#158033","#167F51","#1A8C7E","#1D8DA4","#1969A4","#1646A3","#1423A3","#14005F","#21005F","#31005F","#41005F","#4B0057","#470042","#470031","#47000B","#470C0B","#471C0B","#472C0C","#574D0F","#424A0C","#324A0C","#234A0C","#154B0B","#0F4A1D","#0F4A2C","#14594C","#16595F","#14475F","#13355F","#11225F"];
/** The Pro Tools color a sort will really use: nearest by "redmean", as the engine's nearest_palette_index. */
export function snap(hex: string): string {
  const rgb = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
  const [r1, g1, b1] = rgb(hex);
  const far = (p: string) => { const [r2, g2, b2] = rgb(p), m = (r1 + r2) / 2; return (2 + m / 256) * (r1 - r2) ** 2 + 4 * (g1 - g2) ** 2 + (2 + (255 - m) / 256) * (b1 - b2) ** 2; };
  return PALETTE.reduce((a, p) => (far(p) < far(a) ? p : a));
}
