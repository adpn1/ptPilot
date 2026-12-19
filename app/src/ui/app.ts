import type { Preview, Result, Settings, Snippet, Status, Switch, Word } from "../types";
import { $, flip, MAC } from "./dom";
import { watchMouse } from "./mascot";
import { play, setSounds } from "./sound";
import { api, ask, groupOf, ordered, Problem, rowOf, S, snap, trackName, type Edits, type Screen } from "./state";
import * as view from "./views";

// ---- drawing

const page = $("#page");
let shown: Screen | null = null;

function draw(): void {
  const same = shown === S.screen, scroll = document.querySelector(".scroll")?.scrollTop ?? 0;
  const typing = document.activeElement as HTMLInputElement | null, field = typing?.dataset?.field, caret = typing?.selectionStart ?? 0;
  const opened = !$("#over").innerHTML && (S.sheet || S.how);
  $("#bar").innerHTML = view.bar();
  page.className = same ? "" : "in";
  page.innerHTML = view[S.screen]();
  $("#over").innerHTML = view.over();
  shown = S.screen;
  const box = document.querySelector(".scroll");
  if (box && same) box.scrollTop = scroll;
  if (field === "name" || field === "find") {
    const el = document.querySelector<HTMLInputElement>(`[data-field=${field}]`);
    el?.focus();
    el?.setSelectionRange(caret, caret);
  }
  if (S.screen === "work" && S.work.part !== null) stripes();
  if (opened) document.querySelector<HTMLElement>("#over .go")?.focus();
}
function to(screen: Screen): void { S.screen = screen; if (screen !== "card") hush(); draw(); }
const say = (text: string) => { $("#say").textContent = text; };

/** The little track stack on the working page: falls into order as the work moves on. */
function stripes(): void {
  const all = [...document.querySelectorAll<HTMLElement>("#stack i")], step = ($("#stack").clientHeight - 20) / Math.max(all.length, 1);
  const sorted = Math.floor(S.work.part! * all.length * 1.05);
  all.forEach((el, i) => {
    el.style.height = `${Math.max(1.5, step - Math.min(3, step * 0.25))}px`;
    el.style.top = `${10 + (i < sorted ? i : Number(el.dataset.from)) * step}px`;
    if (i < sorted) el.style.background = el.dataset.to!;
  });
}

// ---- Pro Tools status, every two seconds while the home page is up

let polling = false;
async function poll(): Promise<void> {
  if (polling || S.screen !== "home" || S.busy || document.hidden) return;
  polling = true;
  try {
    const s = await ask<Status>("status");
    if (S.screen === "home" && !S.busy && JSON.stringify(s) !== JSON.stringify(S.status)) { S.status = s; draw(); }
  } catch { /* the next one will tell */ } finally { polling = false; }
}
setInterval(poll, 2000);
document.addEventListener("visibilitychange", poll);

function trouble(e: unknown): void {
  const p = e instanceof Problem ? e : new Problem("BUG", "Something went wrong inside ptPilot.");
  S.dialog = null;
  if (!(e instanceof Problem)) console.error(e);
  S.busy = "";
  S.error = { text: p.message, log: ["BUG", "PRO_TOOLS", "HELPER_LOST", "BUILD_FAILED", "SORT_FAILED"].includes(p.code), undo: false };
  play("oops");
  to("oops");
  say(p.message);
  if (p.code === "SORT_FAILED" || p.code === "HELPER_LOST") void offerUndo();
}
/** A sort that broke halfway leaves a half-made copy open. Offer the way back right there. */
async function offerUndo(): Promise<void> {
  for (let i = 0; i < 15 && S.screen === "oops"; i++) { // the engine may still be starting again
    const s = await ask<Status>("status").catch(() => null);
    if (s) S.status = s;
    if (s?.state === "open") { if (s.undo && S.screen === "oops") { S.error!.undo = true; draw(); } return; }
    await new Promise((r) => setTimeout(r, 1000));
  }
}
const act = (job: () => unknown) => { Promise.resolve().then(job).catch(trouble); };

/** Show `label` on the button while `job` runs. */
async function wait<T>(label: string, job: () => Promise<T>): Promise<T> {
  S.busy = label;
  draw();
  try { return await job(); } finally { S.busy = ""; }
}

// ---- the list

function showSong(p: Preview): void {
  Object.assign(S, { song: p, overrides: {}, layout: {}, past: [], view: "after" });
  snippets.clear();
  if (!p.plan) return to("list");
  S.view = "before"; // start on the mess, then let it fall into place
  to("list");
  setTimeout(() => {
    if (S.screen !== "list" || S.view !== "before") return;
    S.view = "after";
    flip(draw, 14);
    play("place", 2);
  }, 750);
}
/** Plan again with changed edits. Every change can be undone with Ctrl+Z. */
async function replan(next: Partial<Edits>, remember = true): Promise<void> {
  const edits = { overrides: next.overrides ?? S.overrides, layout: next.layout ?? S.layout };
  S.song = await ask<Preview>(S.song!.kind === "stems" ? "preview_stems" : "preview", edits);
  if (remember) S.past.push({ overrides: S.overrides, layout: S.layout });
  Object.assign(S, edits);
}
const names = (skip = "") => S.song!.plan!.rows.filter((r) => !r.new && r.name !== skip).map((r) => r.name);
const chime = (group: string) => play("place", S.settings!.groups.findIndex((g) => g.id === group) + 1);

/** Dropped on a group: into it. With an order of its own, at the bottom of that group. */
async function move(name: string, group: string): Promise<void> {
  if (rowOf(name)?.group === group) return;
  let order = S.layout.order;
  if (order) {
    const rows = S.song!.plan!.rows.filter((r) => !r.new && r.name !== name), last = rows.map((r) => r.group).lastIndexOf(group);
    order = rows.map((r) => r.name);
    order.splice(last < 0 ? order.length : last + 1, 0, name);
  }
  await replan({ overrides: { ...S.overrides, [name]: { group } }, layout: { ...S.layout, order } });
  chime(group);
  flip(draw, 0);
}
/** Dropped next to another track: right there, in that track's group. */
async function reorder(name: string, next: string, after: boolean): Promise<void> {
  const from = rowOf(name)!, dest = rowOf(next)!, order = names(name);
  order.splice(order.indexOf(next) + (after ? 1 : 0), 0, name);
  const regroup = dest.group !== from.group && !(from.group === "mix" || from.why === "mix track");
  if (!regroup && order.join("\n") === names().join("\n")) return;
  await replan({ overrides: regroup ? { ...S.overrides, [name]: { group: dest.group } } : S.overrides, layout: { ...S.layout, order } });
  chime(dest.group);
  flip(draw, 0);
}
/** A folder dragged above or below another, for this song only. */
async function moveGroup(id: string, next: string, after: boolean): Promise<void> {
  const ids = ordered().map((g) => g.id).filter((g) => g !== id);
  ids.splice(ids.indexOf(next) + (after ? 1 : 0), 0, id);
  if (ids.join() === ordered().map((g) => g.id).join()) return;
  await replan({ layout: { ...S.layout, groups: ids } });
  chime(id);
  flip(draw, 0);
}
async function undoEdit(): Promise<void> {
  const last = S.past.pop();
  if (!last) return;
  await replan(last, false);
  play("back");
  flip(draw, 0);
}
function show(which: "before" | "after"): void { if (S.view !== which) { S.view = which; flip(draw); } }

// ---- one track at a time, with sound

const snippets = new Map<string, Promise<Snippet | null>>();
const audio = new Audio();
let frame = 0;
function snippet(name: string): Promise<Snippet | null> {
  if (!snippets.has(name)) snippets.set(name, ask<Snippet | null>("snippet", { track: name, kind: S.song!.kind }).catch(() => null));
  return snippets.get(name)!;
}
function hush(): void {
  audio.pause();
  cancelAnimationFrame(frame);
  document.querySelector(".pilot.listen")?.classList.remove("beat");
  document.querySelectorAll(".wave i.p").forEach((b) => b.classList.remove("p"));
}
function listen(): void {
  const s = S.card.snippet;
  if (!s) return;
  if (!audio.paused) return hush();
  audio.src = `data:audio/wav;base64,${s.wav}`;
  audio.play().catch(() => {});
  const tick = () => {
    const bars = document.querySelectorAll(".wave i"), at = (audio.currentTime / (audio.duration || s.seconds)) * bars.length;
    bars.forEach((b, i) => b.classList.toggle("p", i < at));
    document.querySelector(".pilot.listen")?.classList.add("beat");
    if (audio.ended) hush(); else frame = requestAnimationFrame(tick);
  };
  tick();
}
async function openCards(queue: string[], at = 0): Promise<void> {
  S.card = { queue, at, group: null, snippet: undefined, learn: null, remember: false };
  hush();
  to("card");
  const name = trackName(), [snip, learn] = await Promise.all([snippet(name), ask<string | null>("learnable", { name })]);
  if (S.screen !== "card" || trackName() !== name) return;
  Object.assign(S.card, { snippet: snip, learn });
  draw();
  listen();
  if (queue[at + 1]) void snippet(queue[at + 1]);
}
async function place(group: string, slot: string | null): Promise<void> {
  const c = S.card, name = trackName();
  if (c.remember && c.learn && groupOf(group)) S.settings = await ask<Settings>("remember", { name, group, slot });
  await replan({ overrides: { ...S.overrides, [name]: { group, slot } } });
  if (group === "delete") play("back"); else chime(group);
  if (c.at + 1 < c.queue.length) return openCards(c.queue, c.at + 1);
  S.view = "after";
  to("list");
  const row = document.querySelector<HTMLElement>(`.track[data-key="${CSS.escape(name)}"]`);
  row?.scrollIntoView({ block: "center" });
  row?.animate([{ transform: "scale(1.04)", filter: "brightness(1.4)" }, { transform: "none", filter: "none" }], { duration: 700 });
}
/** Place every mystery track by its sound. What ptPilot isn't sure about stays a question. */
async function guessAll(): Promise<void> {
  if (S.busy) return;
  const asks = S.song!.plan!.ask, next = { ...S.overrides };
  await wait("Listening…", async () => {
    for (const name of asks) {
      const g = (await snippet(name))?.guess;
      if (g && groupOf(g.group)) next[name] = { group: g.group, guess: true };
    }
  });
  const left = asks.filter((n) => !next[n]).length;
  if (left < asks.length) await replan({ overrides: next });
  play("place", 3);
  flip(draw, 14);
  say(`Placed ${asks.length - left}, not sure about ${left}`);
}
function pickGroup(id: string): void {
  const g = groupOf(id);
  if (!g) return;
  if (g.slots.length < 2) return act(() => place(id, g.slots[0]?.id ?? null));
  S.card.group = g;
  play("tap");
  draw();
}
function cardBack(): unknown {
  const c = S.card;
  if (c.group) { c.group = null; return draw(); }
  if (c.at > 0) return openCards(c.queue, c.at - 1);
  S.view = "after";
  return to("list");
}
function trash(): void {
  S.sheet = {
    title: "Are you sure you want to delete this?", text: `“${trackName()}” won't be in the sorted copy. Your original song keeps it.`, yes: "Delete it", icon: "trash",
    act: () => act(() => place("delete", null)),
  };
  draw();
}

// ---- the real work

async function start(): Promise<void> {
  const p = S.song!, stems = p.kind === "stems";
  if (stems) {
    if (!S.build.name.trim()) return $("[data-field=name]").focus();
    if (!S.build.place) await choosePlace();
    if (!S.build.place) return;
    const s = await ask<Status>("status");
    if (s.state === "closed" || s.state === "starting") throw new Problem("NO_PRO_TOOLS", "Open Pro Tools first, then build the song.");
    if (s.state === "open") {
      S.sheet = {
        title: "One song at a time", text: `“${s.name}” is open in Pro Tools. Save and close it, then build the new one?`, yes: "Save and close it",
        act: () => act(async () => { await wait("Closing…", () => ask("close_song", { path: s.path })); await start(); }),
      };
      return draw();
    }
  }
  S.work = { title: stems ? `Building ${S.build.name.trim()}` : `Sorting ${p.name}`, what: "Getting ready", part: 0 };
  to("work");
  say(S.work.title);
  S.result = stems ? await ask<Result>("build", { name: S.build.name.trim(), location: S.build.place, overrides: S.overrides, layout: S.layout })
    : await ask<Result>("sort", { path: p.path, overrides: S.overrides, layout: S.layout });
  const bad = S.result.problems.length > 0;
  play(bad ? "oops" : "done");
  to("done");
  say(bad ? "Finished, with something to check" : "Sorted");
}
async function swap(which: "undo" | "redo"): Promise<void> {
  const pair = S.screen === "done" ? { original: S.result!.original!, copy: S.result!.copy } : S.status[which], undo = which === "undo";
  if (!pair) return;
  S.work = { title: undo ? "Undo" : "Redo", what: undo ? "Opening your original" : "Opening the sorted copy", part: null };
  to("work");
  S.status = await ask<Status>("switch", { to: undo ? pair.original : pair.copy });
  play("back");
  to("home");
  say(undo ? "Back in the original" : "Back in the sorted copy");
}
async function choosePlace(): Promise<void> {
  const f = await api.pickFolder("Where should the new song go?");
  if (f) { S.build.place = f; draw(); }
}
async function scan(paths: string[]): Promise<void> {
  if (!paths.length || S.busy) return;
  const p = await wait("Reading…", () => ask<Preview>("scan", { paths }));
  S.build = { name: p.name, place: p.folder ?? "" };
  showSong(p);
}

// ---- settings

/** One save at a time, each on top of the last: two quick changes must not both start from the same old settings. */
let saving: Promise<void> = Promise.resolve();
function save(change: (s: Settings) => void): Promise<void> {
  saving = saving.catch(() => {}).then(async () => {
    const s = structuredClone(S.settings!);
    change(s);
    S.settings = await ask<Settings>("save_settings", { settings: s });
    useSwitches();
    draw();
  });
  return saving;
}
function useSwitches(): void { setSounds(S.settings!.sounds); api.applySwitches(S.settings!); }
function shift<T>(list: T[], from: number, dest: number): void { const [x] = list.splice(from, 1); list.splice(dest, 0, x); }

async function goHome(): Promise<void> {
  if (!S.settings) return hello();
  S.find = "";
  to("home");
  await poll();
}
const closeOver = () => { S.how = false; S.sheet = null; draw(); };

// ---- clicks

const DO: Record<string, (d: DOMStringMap) => unknown> = {
  home: goHome,
  music: async () => { if (!S.demo && !S.settings!.always_on_top) api.window("minimize"); await goHome(); },
  close: () => api.window("close"),
  minimize: () => api.window("minimize"),
  log: () => api.openData(),
  pin: () => save((s) => { s.always_on_top = !s.always_on_top; }),
  settings: () => S.screen === "settings" ? goHome() : S.settings && S.screen !== "work" && !S.busy && to("settings"),
  "demo-on": async () => { await api.demo(true); await hello(); },
  "demo-off": async () => { if (S.screen !== "work") { await api.demo(false); await hello(); } },
  how: () => { S.how = true; draw(); },
  "how-done": closeOver,

  read: async () => { if (!S.busy) showSong(await wait("Reading the song…", () => ask<Preview>("read"))); },
  "pick-stems": async () => { const f = await api.pickFolder("Pick the folder with your stems"); if (f) await scan([f]); },
  undo: () => swap("undo"),
  redo: () => swap("redo"),

  "view-before": () => show("before"),
  "view-after": () => show("after"),
  "undo-edit": undoEdit,
  guess: guessAll,
  ears: () => openCards([...S.song!.plan!.ask]),
  "card-one": (d) => openCards([d.name!]),
  restore: async (d) => { const { [d.name!]: _, ...rest } = S.overrides; await replan({ overrides: rest }); flip(draw, 0); },
  place: choosePlace,
  start,

  replay: listen,
  group: (d) => pickGroup(d.id!),
  slot: (d) => place(S.card.group!.id, d.id!),
  "slot-any": () => place(S.card.group!.id, null),
  leave: () => place("unsorted", null),
  trash,
  remember: () => { S.card.remember = !S.card.remember; draw(); },
  "card-back": cardBack,

  "sheet-yes": () => { const yes = S.sheet!.act; S.sheet = null; draw(); yes(); },
  "sheet-no": closeOver,

  switch: (d) => save((s) => { const k = d.id as Switch; s[k] = !s[k]; }),
  "group-folder": (d) => save((s) => { const g = s.groups[Number(d.i)]; g.folder = !g.folder; }),
  "move-group": (d) => save((s) => shift(s.groups, Number(d.i), Number(d.i) + Number(d.by))),
  subs: (d) => { S.subs = S.subs === d.id ? null : d.id!; draw(); },
  "move-slot": (d) => save((s) => shift(s.groups[Number(d.g)].slots, Number(d.i), Number(d.i) + Number(d.by))),
  forget: (d) => save((s) => { s.words = s.words.filter((w) => w.text !== d.id); }),
  mute: (d) => save((s) => { s.muted_words = s.muted_words.includes(d.id!) ? s.muted_words.filter((m) => m !== d.id) : [...s.muted_words, d.id!]; }),
  teach: (d) => { const text = S.find.trim().toLowerCase(); S.find = ""; return save((s) => { s.words = [...s.words.filter((w) => w.text !== text), { text, group: d.id!, slot: null }]; }); },
  reset: () => {
    S.sheet = {
      title: "Reset the rules?", text: "Order, colors, folders and the words you taught go back to how they came.", yes: "Reset",
      act: () => act(async () => { S.settings = await ask<Settings>("reset_settings"); useSwitches(); draw(); }),
    };
    draw();
  },
};
const CLICKY = new Set(["settings", "home", "switch", "pin", "view-before", "view-after", "remember", "read", "ears", "guess", "card-one", "group-folder",
  "move-group", "move-slot", "subs", "how"]);

document.addEventListener("click", (e) => {
  if (e.target === $("#over") && (S.how || S.sheet)) return closeOver(); // a click beside the sheet
  const el = (e.target as HTMLElement).closest<HTMLButtonElement>("[data-do]");
  if (!el || el.disabled) return;
  if (CLICKY.has(el.dataset.do!)) play("tap");
  const d = { ...el.dataset };
  act(() => DO[d.do!](d));
});
document.addEventListener("input", (e) => {
  const el = e.target as HTMLInputElement;
  if (el.dataset.field === "name") S.build.name = el.value;
  if (el.dataset.field === "find") { S.find = el.value; $("#words").innerHTML = view.words(); }
});
document.addEventListener("change", (e) => {
  const el = e.target as HTMLInputElement, i = Number(el.dataset.i), value = el.type === "color" ? snap(el.value) : el.value.trim(), field = el.dataset.field;
  if (field === "color") act(() => save((s) => { s.groups[i].color = value; }));
  if (field === "other_color" || field === "mix_color") act(() => save((s) => { s[field] = value; }));
  if (field === "group-name") act(() => save((s) => { if (value) s.groups[i].name = value; }));
  if (field === "tint") act(async () => { await replan({ layout: { ...S.layout, colors: { ...S.layout.colors, [el.dataset.id!]: value } } }); draw(); });
});

// ---- keys

document.addEventListener("keydown", (e) => {
  const el = e.target as HTMLElement;
  if (el.matches("input[type=text]")) { if (e.key === "Enter") el.blur(); return; }
  if (S.sheet || S.how) { if (e.key === "Escape") closeOver(); return; }
  if (S.screen === "card" && !e.ctrlKey && !e.metaKey && !e.altKey) {
    const n = Number(e.key), g = S.card.group;
    if (e.key === " ") { e.preventDefault(); listen(); }
    else if (e.key === "0") act(() => place(g ? g.id : "unsorted", null));
    else if (n >= 1 && g) { if (g.slots[n - 1]) act(() => place(g.id, g.slots[n - 1].id)); }
    else if (n >= 1) { if (S.settings!.groups[n - 1]) pickGroup(S.settings!.groups[n - 1].id); }
    else if (e.key === "Delete" && !g) trash();
    else if (e.key === "Escape" || e.key === "Backspace") act(cardBack);
    return;
  }
  if (S.screen === "list" && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") { e.preventDefault(); act(undoEdit); }
  if (e.key === "Escape" && ["list", "settings", "done", "oops"].includes(S.screen)) act(goHome);
});

// ---- drags: tracks and folders in the list, groups and sub-preferences in settings, files from Explorer

type Drag = { kind: "track" | "sec" | "group" | "slot"; id: string; group?: string; pin?: boolean; g?: string };
let dragged: Drag | null = null;
let after = false; // dropping below the middle of the row under the pointer
/** Where the dragged thing would land: a row (next to it), a section (into it), a group row or a sub-preference. */
function landing(e: Event): HTMLElement | null {
  const at = e.target as HTMLElement, d = dragged;
  if (!d || !at.closest) return null;
  if (d.kind === "group") return at.closest(".grp:not(.fixed)");
  if (d.kind === "slot") return at.closest(`.slotx[data-g="${d.g}"]`);
  if (d.kind === "sec") { const sec = at.closest<HTMLElement>(".sec"); return sec && sec.dataset.group !== d.id && groupOf(sec.dataset.group!) ? sec : null; }
  const row = at.closest<HTMLElement>(".list .track"), sec = at.closest<HTMLElement>(".sec");
  if (row && row.dataset.name !== d.id && (d.pin ? row.dataset.group === d.group : row.dataset.group !== "mix")) return row;
  return !d.pin && sec?.dataset.group !== "mix" ? sec : null;
}
function dragOver(): void {
  dragged = null;
  page.classList.remove("dragging", "folding");
  document.body.classList.remove("drop");
  document.querySelectorAll(".over, .lift, .above, .below").forEach((x) => x.classList.remove("over", "lift", "above", "below"));
}
document.addEventListener("dragstart", (e) => {
  const el = e.target as HTMLElement;
  dragged = el.matches(".track") ? { kind: "track", id: el.dataset.name!, group: el.dataset.group, pin: !!el.dataset.pin }
    : el.matches(".cap[data-sec]") ? { kind: "sec", id: el.dataset.sec! }
    : el.matches(".grp") ? { kind: "group", id: el.dataset.i! } : el.matches(".slotx") ? { kind: "slot", id: el.dataset.i!, g: el.dataset.g } : null;
  if (!dragged) return;
  e.dataTransfer!.effectAllowed = "move";
  e.dataTransfer!.setData("text/plain", dragged.id);
  el.classList.add("lift");
  const kind = dragged.kind;
  if (kind === "track" && !dragged.pin) setTimeout(() => page.classList.add("dragging"));
  if (kind === "sec") setTimeout(() => page.classList.add("folding")); // only the folder bars while one moves
});
document.addEventListener("dragover", (e) => {
  e.preventDefault(); // also keeps a dropped file from replacing the page
  const files = !dragged && S.screen === "home" && !!e.dataTransfer?.types.includes("Files"), land = landing(e);
  document.querySelectorAll(".over, .above, .below").forEach((x) => x !== land && x.classList.remove("over", "above", "below"));
  if (land) {
    const box = land.getBoundingClientRect(), mark = land.matches(".track") || dragged!.kind === "sec"; // a line where it will go
    after = e.clientY > box.top + box.height / 2;
    land.classList.toggle("above", mark && !after);
    land.classList.toggle("below", mark && after);
    land.classList.toggle("over", !mark);
  }
  document.body.classList.toggle("drop", files);
  if (e.dataTransfer) e.dataTransfer.dropEffect = land ? "move" : files ? "copy" : "none";
});
document.addEventListener("dragleave", (e) => { if (!e.relatedTarget) document.body.classList.remove("drop"); });
document.addEventListener("dragend", dragOver);
document.addEventListener("drop", (e) => {
  e.preventDefault();
  const d = dragged, land = landing(e), files = [...(e.dataTransfer?.files ?? [])];
  dragOver();
  if (d && land) {
    const from = Number(d.id), dest = Number(land.dataset.i);
    if (d.kind === "track") act(() => land.matches(".track") ? reorder(d.id, land.dataset.name!, after) : move(d.id, land.dataset.group!));
    if (d.kind === "sec") act(() => moveGroup(d.id, land.dataset.group!, after));
    if (d.kind === "group") act(() => save((s) => shift(s.groups, from, dest)));
    if (d.kind === "slot") act(() => save((s) => shift(s.groups[Number(d.g)].slots, from, dest)));
  } else if (!d && files.length && S.screen === "home") act(() => scan(files.map((f) => api.pathOf(f)).filter(Boolean)));
});

// ---- start

async function hello(): Promise<void> {
  document.body.classList.toggle("mac", MAC);
  S.demo = await api.isDemo();
  const got = await ask<{ settings: Settings; builtin: Word[]; notice: string | null }>("get_settings");
  Object.assign(S, {
    settings: got.settings, words: got.builtin, status: { state: "offline" }, busy: "", song: null,
    sheet: got.notice ? { title: "Fresh rules", text: got.notice, yes: "OK", act: () => {} } : null,
  });
  useSwitches();
  to("home");
  await poll();
}
api.on((e) => {
  if (e.event === "lost" && e.final) return trouble(new Problem("HELPER_LOST", "ptPilot's engine keeps stopping. Restart ptPilot. If it happens again, the log says why."));
  if (e.event === "progress" && S.screen === "work") {
    const pc = String(Math.round(e.part * 100));
    Object.assign(S.work, { what: e.what, part: e.part });
    $("#pc").textContent = pc;
    $("#what").textContent = e.what;
    $(".line i").style.width = `${pc}%`;
    $(".line").setAttribute("aria-valuenow", pc);
    stripes();
  }
  if (e.event === "dialog") {
    S.dialog = e.title;
    draw();
    if (e.title) { play("oops"); say(`Pro Tools is asking: ${e.title}`); }
  }
});
watchMouse(api.onCursor);
draw();
api.version().then((v) => { S.version = v; });
act(hello);
