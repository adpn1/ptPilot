/** The messages the Python helper (src/ptpilot/service.py) sends and takes. */
export interface Slot { id: string; label: string }
export interface Group { id: string; name: string; color: string; folder: boolean; slots: Slot[] }
export interface Word { text: string; group: string; slot: string | null }
export type Switch = "use_folders" | "use_colors" | "ask_unknown" | "sound_check" | "tidy_names" | "open_with_pro_tools" | "always_on_top" | "sounds";
export type Settings = Record<Switch, boolean> & {
  version: number; groups: Group[]; words: Word[]; muted_words: string[]; other_color: string; mix_color: string;
};

export interface Track { name: string; type: string; color: string | null; parent: string | null; clips: boolean }
export interface Row {
  name: string; parent: string | null; type: string; group: string; color: string | null; new: boolean;
  slot: string | null; why: string; depth: number; ask: boolean; old_index: number;
}
export interface Plan { rows: Row[]; ask: string[]; removed_folders: string[]; counts: Record<string, number>; deleted: string[] }
export interface Preview {
  kind: "session" | "stems"; name: string; path?: string; folder?: string; copy?: string;
  before: Track[]; plan?: Plan; warnings: string[]; blocked: string | null;
}
export interface Pair { original: string; copy: string; when: string }
export interface Status {
  state: "closed" | "starting" | "dialog" | "empty" | "open" | "offline";
  path?: string; name?: string; tracks?: number; dialog?: string; undo?: Pair; redo?: Pair; demo?: boolean;
}
export interface Result {
  original: string | null; copy: string; problems: string[]; seconds: number; tracks: number; clips: number; plugins: number;
  sound: { verdict: "identical" | "same" | "different" | "silent" | "skipped"; text: string } | null; counts: Record<string, number>; bpm?: number | null;
}
export interface Guess { group: string; sure: number }
export interface Snippet { wav: string; peaks: number[]; seconds: number; guess: Guess | null }
export type Override = { group: string; slot?: string | null; guess?: boolean };
export type Overrides = Record<string, Override>;
/** This song only: folder order, colors ("unsorted" and "mix" too), track order. Empty = the house rules. */
export interface Layout { groups?: string[]; colors?: Record<string, string>; order?: string[] }

export type Answer<T = unknown> = { ok: true; result: T } | { ok: false; error: { code: string; text: string } };
export type HelperEvent =
  | { event: "ready" } | { event: "lost"; final: boolean }
  | { event: "progress"; what: string; part: number } | { event: "dialog"; title: string | null };

/** What the page may use. Made in preload.ts. */
export interface Bridge {
  ask<T>(what: string, args?: object): Promise<Answer<T>>;
  on(listener: (e: HelperEvent) => void): void;
  onCursor(listener: (x: number, y: number) => void): void;
  pickFolder(title: string): Promise<string | null>;
  pathOf(file: File): string;
  demo(on: boolean): Promise<void>;
  isDemo(): Promise<boolean>;
  applySwitches(s: { always_on_top: boolean; open_with_pro_tools: boolean }): void;
  window(action: "minimize" | "close"): void;
  openData(): void;
  version(): Promise<string>;
}
