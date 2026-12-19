/** State -> HTML. Nothing here changes anything; clicks carry data-do names that app.ts handles. */
import type { Group, Row, Word } from "../types";
import { esc, ic, MAC, many, paint } from "./dom";
import { pilot } from "./mascot";
import { S, groupOf, ordered, rowOf, tintOf, trackName } from "./state";

const go = (act: string, label: string, icon = "plus", off = false) =>
  `<button class="go" data-do="${act}" ${off ? "disabled" : ""}><span>${label}</span><i class="${icon}">${ic(icon)}</i></button>`;
const dot = (act: string, icon: string, label: string, extra = "") =>
  `<button class="dot ${extra}" data-do="${act}" aria-label="${label}" title="${label}">${ic(icon)}</button>`;
const back = () => dot("home", "back", "Back");
const line = (act: string, label: string) => `<button class="mono link" data-do="${act}">${label}</button>`;

export function bar(): string {
  const pinned = S.settings?.always_on_top;
  return `<div class="row-x"><div class="logo wide">ptPilot${pilot("idle", 26)}</div>
    ${S.demo ? `<button class="badge demo" data-do="demo-off" title="Back to the real Pro Tools">made-up song ×</button>` : ""}</div>
  <div class="row-x">${dot("pin", "pin", pinned ? "Stop keeping on top" : "Keep on top", pinned ? "on" : "")}
    ${dot("settings", "tune", "Settings", S.screen === "settings" ? "on" : "")}${MAC ? "" : dot("minimize", "min", "Minimize") + dot("close", "x", "Close")}</div>`;
}

// ---- home

export function home(): string {
  const s = S.status, open = s.state === "open";
  const face = open ? "idle" : s.state === "dialog" ? "worry" : "sleep";
  const words: Record<string, [string, string, string]> = {
    open: ["Open in Pro Tools", esc(s.name), ""],
    closed: ["Pro Tools is closed", "Zzz. Wake me up.", "Open Pro Tools and a song. I'll notice."],
    starting: ["Pro Tools is starting", "Stretching…", "One moment, it's almost there."],
    empty: ["Pro Tools is open", "No song yet", "Open one, or start fresh from stems below."],
    dialog: ["Pro Tools is asking", esc(s.dialog), "Answer that window in Pro Tools, then I can go on."],
    offline: ["Starting", "Warming up", ""],
  };
  const [small, big, text] = words[s.state];
  const long = open && (s.name?.length ?? 0) > 22;
  const swap = s.undo ? ["undo", "Undo, back to the original"] : s.redo ? ["redo", "Redo, open the sorted copy"] : null;
  const rings = S.settings?.groups.map((g) => `<span class="ring" style="${paint(g.color)}"></span>`).join("") ?? "";
  return `<button class="how mono" data-do="how"><span class="q">?</span><span class="ul">Curious how it works?</span></button>
  <section class="tile hero ${open ? "song" : ""}">
    <div class="row-x between"><span class="mono">${small}</span>${open ? `<span class="badge">${many(s.tracks ?? 0, "track")}</span>` : ""}</div>
    ${swap ? `<button class="pill small left" data-do="${swap[0]}" ${S.busy ? "disabled" : ""}>${ic(swap[0])}${swap[1]}</button>` : ""}
    <div class="face">${pilot(face, 236)}</div>
    <div><h1 class="${long ? "long" : ""}" title="${esc(s.name)}">${big}</h1>${text ? `<p class="under">${text}</p>` : ""}</div>
    ${open ? go("read", S.busy || (s.undo ? "Tidy it again" : "Clean it up"), "plus", !!S.busy) : ""}
    ${s.state === "closed" ? `<button class="pill left" data-do="demo-on">Try it on a made-up song</button>` : ""}
  </section>
  <div class="bottom">
    <button class="tile cream rules" data-do="settings"><span class="row-x between"><span class="dot">${ic("tune")}</span><span class="rings">${rings}</span></span>
      <span><h2>House rules</h2><span class="mono">Your order, your colors</span></span></button>
    <button class="tile hot stems" data-do="pick-stems" ${S.busy ? "disabled" : ""}><span class="dot">${ic("in")}</span>
      <span><h2>New song from stems</h2><span class="mono">Drop files here, or click</span></span></button>
  </div>`;
}

const STEPS: [string, string][] = [
  ["Open a song in Pro Tools", "I spot it on my own. No button needed."],
  ["Hit Clean it up", "I read every track name and file it into your groups. I know 600-odd words, from “kick” to “adlib”."],
  ["Meet the mysteries", "Something named “Audio 14”? I play it, you point. Or I guess by ear."],
  ["Make it yours", "Drag tracks, shuffle folders, swap colors. Nothing changes until you hit Sort it."],
  ["I sort a copy", "Your song gets saved and copied, and only the copy gets sorted. The original stays as it was, and Undo is one click."],
];

export function how(): string {
  const colors = S.settings?.groups.map((g) => g.color) ?? [];
  return `<section class="tile how-to" role="dialog" aria-modal="true" aria-labelledby="how-title">
    <div class="face">${pilot("idle", 84)}</div>
    <span class="mono">The flight plan</span><h1 id="how-title">How it works</h1>
    <ol>${STEPS.map(([b, t], i) => `<li><i style="${paint(colors[i % colors.length])}">${i + 1}</i><span><b>${b}</b>${t}</span></li>`).join("")}</ol>
    <p class="tip"><b>Got stems?</b> Drop the folder on New song from stems. I build the session, already sorted.</p>
    <p class="mono soft center">Nothing ever leaves this computer</p>
    ${go("how-done", "Got it", "tick")}</section>`;
}

// ---- the list

const KIND: Record<string, string> = { TT_RoutingFolder: "routing folder", TT_BasicFolder: "folder", TT_Aux: "aux", TT_Instrument: "instrument",
  TT_Master: "master", TT_Midi: "midi", TT_Vca: "vca" };

function track(r: Row): string {
  const box = r.type.endsWith("Folder"), pin = r.group === "mix" || r.why === "mix track"; // pinned: reorder in place only
  const pad = 16 * Math.max(0, r.depth - (S.song!.plan!.rows.some((x) => x.new && x.group === r.group) ? 1 : 0));
  const why = r.ask ? "who's this?" : box ? KIND[r.type] : r.why === "mix track" ? KIND[r.type] ?? "mix" : r.why;
  const cls = ["track", r.ask && "ask", r.group === "mix" && !box && "mix", box && "box"].filter(Boolean).join(" ");
  const inside = `<span class="chip"></span>${box ? ic("folder") : ""}<span class="nm cut">${esc(r.name)}</span><span class="why mono cut">${esc(why)}</span>`;
  const look = `data-key="${esc(r.name)}" data-name="${esc(r.name)}" data-group="${esc(r.group)}" style="${paint(r.color ?? S.song!.before[r.old_index]?.color)};margin-left:${pad}px;width:calc(100% - ${pad}px)"`;
  if (box) return `<div class="${cls}" ${look}>${inside}</div>`;
  return pin ? `<div class="${cls}" ${look} draggable="true" data-pin="1" title="Drag to reorder">${inside}</div>`
    : `<button class="${cls}" ${look} draggable="true" data-do="card-one">${inside}</button>`;
}

function section(id: string, name: string, color: string): string {
  const rows = S.song!.plan!.rows.filter((r) => r.group === id), real = rows.filter((r) => !r.new);
  const count = real.filter((r) => !r.type.endsWith("Folder")).length, folder = rows.some((r) => r.new);
  const tint = S.settings!.use_colors ? `<label class="tint" title="Pick a color for this song"><input type="color" value="${esc(color)}" data-field="tint"
      data-id="${esc(id)}" aria-label="${esc(name)} color, this song only">${ic(folder ? "folder" : "drop")}</label>` : folder ? ic("folder") : "";
  return `<div class="sec ${real.length ? "" : "empty"}" data-group="${esc(id)}">
    <div class="cap wide" style="${paint(color)}" ${groupOf(id) ? `draggable="true" data-sec="${esc(id)}" title="Drag to move"` : ""}>${tint}
    <span class="cut">${esc(name)}</span><span class="badge">${many(count, "track")}</span></div>${real.map(track).join("")}</div>`;
}

const bold = (names: string[]) => names.map((n) => `<b>${esc(n)}</b>`).join(", ");

export function list(): string {
  const p = S.song!, plan = p.plan;
  if (p.blocked || !plan) {
    return `<section class="tile hero">${back()}<div class="face">${pilot("worry", 170)}</div>
      <div><h1>Not this one, yet</h1><p class="under">${esc(p.blocked)}</p></div>${go("read", "Try again", "redo")}</section>`;
  }
  const asks = plan.ask.length, stems = p.kind === "stems", before = S.view === "before", colored = S.settings!.use_colors;
  const color = (id: string) => (colored ? tintOf(id) : "#3a3a3a");
  const body = before
    ? p.before.map((t) => `<div class="track ${plan.deleted.includes(t.name) ? "gone" : ""}" data-key="${esc(t.name)}" style="${paint(t.color)}${t.parent ? ";margin-left:16px;width:calc(100% - 16px)" : ""}">
        <span class="chip"></span>${t.type.endsWith("Folder") ? ic("folder") : ""}<span class="nm cut">${esc(t.name)}</span></div>`).join("")
    : ordered().map((g) => section(g.id, g.name, color(g.id))).join("") + section("unsorted", "Other", color("unsorted"))
      + (plan.rows.some((r) => r.group === "mix") ? section("mix", "Mix", color("mix")) : "");
  const gone = plan.deleted.map((n) => `<button class="back-in" data-do="restore" data-name="${esc(n)}" title="Keep it after all">${esc(n)}</button>`);
  const notes = [...p.warnings.map(esc),
    ...(plan.removed_folders.length ? [`Old folders that go away: ${bold(plan.removed_folders)}. The tracks inside stay.`] : []),
    ...(gone.length ? [`Deleted from the sorted copy: ${gone.join(", ")}. The original keeps ${gone.length === 1 ? "it" : "them"}. Click a name to bring it back.`] : [])];
  return `<section class="tile head"><div class="row-x">${back()}<h1 class="grow cut" title="${esc(p.name)}">${esc(p.name)}</h1>
      ${S.past.length ? dot("undo-edit", "undo", "Undo last change (Ctrl+Z)") : ""}</div>
    <div class="row-x between"><div class="seg" role="group" aria-label="Show"><button data-do="view-before" class="${before ? "on" : ""}">Now</button>
      <button data-do="view-after" class="${before ? "" : "on"}">Sorted</button></div>
      <span class="mono soft">${before ? many(p.before.length, "track") : "Drag to move, click to hear"}</span></div></section>
  <div class="scroll"><div class="list">${body}</div></div>
  ${notes.length ? `<section class="tile pink mono scrolly notes">${notes.map((w) => `<p>${w}</p>`).join("")}</section>` : ""}
  <section class="tile foot ${asks ? "cream" : ""}">
    ${stems ? `<label class="field"><span class="mono">Name</span><input type="text" data-field="name" value="${esc(S.build.name)}" maxlength="80" spellcheck="false"></label>
      <button class="field" data-do="place" title="${esc(S.build.place)}"><span class="mono">Save in</span>
        <span class="grow cut">${esc(S.build.place) || "Choose a folder"}</span><span class="dot tiny">${ic("folder")}</span></button>` : ""}
    ${asks ? go("ears", `Listen to ${many(asks, "mystery", "mysteries")}`, "wave") + `<div class="row-x links">${line("guess", S.busy || `Guess ${asks === 1 ? "it" : "them"} for me`)}${line("start", `Leave ${asks === 1 ? "it" : "them"} at the bottom`)}</div>`
      : go("start", S.busy || (stems ? "Build the song" : "Sort it"), "plus", !!S.busy) + (stems ? "" : `<span class="mono soft center">Saves your song, then sorts a copy</span>`)}
  </section>`;
}

// ---- one track at a time

function wave(): string {
  const s = S.card.snippet;
  if (!s) return `<div class="wave off">${"<i></i>".repeat(60)}</div>`;
  return `<div class="wave">${s.peaks.map((p) => `<i style="height:${Math.round(Math.max(0.04, p ** 0.6) * 100)}%"></i>`).join("")}</div>`;
}

export function card(): string {
  const c = S.card, name = trackName(), row = rowOf(name), g = c.group, says = c.snippet?.guess && groupOf(c.snippet.guess.group);
  const pick = (act: string, id: string, label: string, color: string, i: number, cls: string) =>
    `<button class="pick wide ${cls}" data-do="${act}" data-id="${esc(id)}" style="${paint(color)}"><span class="cut">${esc(label)}</span>${i < 9 ? `<span class="key mono">${i + 1}</span>` : ""}</button>`;
  const other = `<button class="pick wide other" data-do="leave" style="${paint(tintOf("unsorted"))}"><span class="cut">Other<small class="mono">(leave at bottom)</small></span><span class="key mono">0</span></button>`;
  const picks = g ? g.slots.map((s, i) => pick("slot", s.id, s.label, tintOf(g.id), i, "slim"))
    : [...S.settings!.groups.map((x, i) => pick("group", x.id, x.name, tintOf(x.id), i, says?.id === x.id ? "guess" : "")), other];
  const small = g ? `${esc(g.name)}, but which kind?` : row && !row.ask && row.group !== "unsorted" ? `Now in ${esc(groupOf(row.group)?.name ?? "Mix")}` : "Who's this?";
  const steps = c.queue.length > 1 ? `<div class="steps" aria-label="${c.at + 1} of ${c.queue.length}">${c.queue.map((_, i) => `<i class="${i <= c.at ? "p" : ""}"></i>`).join("")}</div>` : "";
  return `<section class="tile cream ear"><div class="row-x">${dot("card-back", "back", "Back")}${steps}</div>
    <div class="face">${pilot("listen", 124)}</div>
    <div><span class="mono">${small}</span><h1 class="${name.length > 16 ? "long" : ""}">${esc(name)}</h1></div>
    <button data-do="replay" aria-label="Play or stop">${wave()}</button>
    <div class="row-x between"><button class="pill small full" data-do="replay" ${c.snippet ? "" : "disabled"}>${ic("play")} Play <span class="mono">Space</span></button>
      <span class="mono">${says ? `Sounds like <b>${esc(says.name)}</b>?` : c.snippet === null ? "Nothing to hear on this one" : ""}</span></div></section>
  <div class="picks">${picks.join("")}</div>
  <section class="tile row-x between strip">
    ${c.learn && !g ? `<button class="check" role="checkbox" aria-checked="${c.remember}" data-do="remember"><span class="box">${ic("tick")}</span><span>Next time, put “${esc(c.learn)}” tracks here too</span></button>`
      : `<span class="mono soft">${g ? "Number keys work too" : "Pick with the number keys"}</span>`}
    ${g ? `<button class="pill small" data-do="slot-any">Not sure <span class="mono">0</span></button>`
      : `<button class="dot trash" data-do="trash" aria-label="Delete this track" title="Delete this track (Del)">${ic("trash")}</button>`}</section>`;
}

// ---- working, done, trouble

export function work(): string {
  const w = S.work, rows = w.part === null ? [] : S.song?.plan?.rows.filter((r) => !r.new) ?? [], pc = Math.round((w.part ?? 0) * 100);
  return `<section class="tile fly"><span class="mono">${esc(w.title)}</span><div class="face">${pilot(S.dialog ? "worry" : "work", 190)}</div>
    <div style="width:100%">${w.part === null ? "" : `<div class="num wide"><span id="pc">${pc}</span><small>%</small></div>`}<h2 id="what">${esc(w.what)}</h2>
      <div class="line ${w.part === null ? "unknown" : ""}" role="progressbar" aria-label="Progress" aria-valuemin="0" aria-valuemax="100" ${w.part === null ? "" : `aria-valuenow="${pc}"`}><i style="width:${w.part === null ? 30 : pc}%"></i></div></div></section>
  ${w.part === null ? "" : `<section class="tile dark stack" id="stack">${rows.map((r) => `<i data-from="${r.old_index}" style="background:${esc(S.song!.before[r.old_index]?.color ?? "#555")}"
    data-to="${esc(r.color ?? S.song!.before[r.old_index]?.color ?? "#555")}"></i>`).join("")}</section>`}
  <section class="tile mono strip">Hands off Pro Tools for a moment</section>`;
}

export function done(): string {
  const r = S.result!, bad = r.problems.length > 0, colors = S.settings!.groups.map((g) => g.color);
  const stat = (v: number, label: string, cls = "") => `<div class="tile ${cls}"><div class="num wide">${v}</div><span class="mono">${label}</span></div>`;
  const bits = Array.from({ length: 20 }, (_, i) => `<i style="background:${esc(colors[i % colors.length])};--x:${Math.round(Math.cos(i * 0.33) * (90 + (i * 37) % 80))}px;--y:${Math.round(Math.sin(i * 0.33) * (90 + (i * 53) % 90))}px;--a:${i * 47}deg"></i>`);
  const sound = r.sound && { identical: "Sounds identical", same: "Sounds the same", silent: "That part was silent", skipped: "Sound not compared", different: "Sounds different" }[r.sound.verdict];
  return `<section class="tile win"><span class="mono">${r.seconds < 60 ? `${Math.max(1, Math.round(r.seconds))} seconds` : `${Math.floor(r.seconds / 60)} min ${Math.round(r.seconds % 60)} s`}</span>
    <div class="face">${pilot(bad ? "worry" : "happy", 190)}</div>${bad ? "" : `<div class="burst" aria-hidden="true">${bits.join("")}</div>`}
    <div><h1>${bad ? "Have a look" : r.original ? "Sorted." : "Ready."}</h1><p class="under">${r.original ? "You're in the sorted copy now. The original is right where it was." : "Your new song is open in Pro Tools."}</p></div></section>
  <div class="stats">${stat(r.tracks, "Tracks", "cream")}${stat(r.clips, "Clips")}${stat(r.plugins, "Plug-ins", "dark")}</div>
  ${bad ? `<section class="tile hot scrolly"><h2>What I noticed</h2>${r.problems.map((p) => `<p>${esc(p)}</p>`).join("")}</section>` : ""}
  ${sound && !bad ? `<section class="tile row-x fixed"><span class="dot">${ic("wave")}</span><div class="grow"><h2>${sound}</h2>
    <p class="mono soft">${esc(r.sound!.text.replace(/^Sounds (identical|the same)[,.] ?/, ""))}</p></div></section>` : ""}
  ${r.bpm ? `<section class="tile row-x fixed cream"><div class="num wide" style="font-size:32px">${r.bpm}</div><div class="grow"><h2>BPM, by the file names</h2>
    <p class="mono">Pro Tools won't let me set the tempo. That one's yours</p></div></section>` : ""}
  <section class="tile foot">${go("music", "Make music", "play")}
    ${r.original ? `<button class="pill" data-do="undo">${ic("undo")}Undo, back to the original</button>` : ""}</section>`;
}

export function oops(): string {
  return `<section class="tile hero"><span class="mono">That didn't work</span><div class="face">${pilot("worry", 178)}</div>
    <div><h1>Turbulence</h1><p class="under wide-text">${esc(S.error?.text)}</p></div>
    <div class="foot" style="padding:0">${S.status.undo && S.error?.undo ? go("undo", "Back to my original", "undo") + line("home", "Stay here") : go("home", "Back", "back")}${S.error?.log ? line("log", "Open the folder with the error log") : ""}</div></section>`;
}

// ---- settings

const RULES: [string, string, string][] = [
  ["use_folders", "Put groups in folders", "A group with one track never gets one"], ["use_colors", "Color the tracks", "Off keeps the colors you have"],
  ["ask_unknown", "Ask about mystery tracks", "Off leaves them at the bottom"],
  ["sound_check", "Compare the sound after", "Bounces 30 seconds before and after. Adds a few seconds"],
  ["tidy_names", "Tidy stem names", "“NightDrive_Kick_140bpm” becomes “Kick”"],
  ["open_with_pro_tools", "Open with Pro Tools", "Waits by the clock, pops up when Pro Tools starts"], ["always_on_top", "Keep on top", "Same as the pin"],
  ["sounds", "Little sounds", "Clicks and chimes. Previews always play"],
];

export function settings(): string {
  const s = S.settings!;
  const sw = ([id, label, text]: [string, string, string]) => `<button class="set" role="switch" aria-checked="${s[id as "sounds"]}" data-do="switch" data-id="${id}">
    <span><b>${label}</b><br><span class="mono soft low">${text}</span></span><span class="sw"></span></button>`;
  const arrow = (act: string, i: number, by: number, off: boolean, name: string, g = "") =>
    `<button data-do="${act}" data-i="${i}" data-by="${by}" ${g} ${off ? "disabled" : ""} aria-label="Move ${esc(name)} ${by < 0 ? "up" : "down"}">${ic(by < 0 ? "up" : "down")}</button>`;
  const subs = (g: Group, gi: number) => `<div class="subs"><h3 class="wide">Sub-preferences</h3><p class="mono soft">Top to bottom inside ${esc(g.name)}. Drag, or use the arrows</p>
    ${g.slots.map((x, i) => `<div class="slotx" draggable="true" data-g="${gi}" data-i="${i}"><span class="grip">${ic("grip")}</span><span class="mono n">${i + 1}</span>
      <b class="grow cut">${esc(x.label)}</b><span class="mv">${arrow("move-slot", i, -1, i === 0, x.label, `data-g="${gi}"`)}${arrow("move-slot", i, 1, i === g.slots.length - 1, x.label, `data-g="${gi}"`)}</span></div>`).join("")}</div>`;
  const group = (g: Group, i: number) => {
    const open = S.subs === g.id;
    return `<div class="grp" draggable="true" data-i="${i}"><span class="grip">${ic("grip")}</span>
      <input type="color" value="${esc(g.color)}" data-field="color" data-i="${i}" aria-label="Color of ${esc(g.name)}">
      <input type="text" value="${esc(g.name)}" data-field="group-name" data-i="${i}" maxlength="40" spellcheck="false" aria-label="Group name">
      ${g.slots.length > 1 ? `<button class="caret ${open ? "on" : ""}" data-do="subs" data-id="${esc(g.id)}" aria-expanded="${open}" aria-label="Sub-preferences for ${esc(g.name)}" title="Sub-preferences">${ic("down")}</button>` : ""}
      <button class="pill small ${g.folder && s.use_folders ? "full" : ""}" data-do="group-folder" data-i="${i}" aria-pressed="${g.folder}" ${s.use_folders ? "" : "disabled"}>Folder</button>
      <span class="mv">${arrow("move-group", i, -1, i === 0, g.name)}${arrow("move-group", i, 1, i === s.groups.length - 1, g.name)}</span></div>${open ? subs(g, i) : ""}`;
  };
  const loose = (field: "other_color" | "mix_color", name: string, text: string) => `<div class="grp fixed"><span class="grip"></span>
    <input type="color" value="${esc(s[field])}" data-field="${field}" aria-label="Color of ${name}"><span class="grow cut"><b>${name}</b> <span class="mono soft">${text}</span></span></div>`;
  return `<section class="tile head"><div class="row-x">${back()}<h1>House rules</h1></div></section>
  <div class="scroll stacked">
    <section class="tile"><h2>Order and colors</h2><p class="mono soft">Top to bottom, like in Pro Tools</p>
      ${s.groups.map(group).join("")}${loose("other_color", "Other", "Left at the bottom")}${loose("mix_color", "Mix", "Returns, buses, master, print")}</section>
    <section class="tile"><h2>Rules</h2>${RULES.map(sw).join("")}</section>
    <section class="tile dark"><h2>Words I know</h2><p class="mono soft">${S.words.length} built in, ${s.words.length} from you</p>
      <label class="field"><input type="text" data-field="find" value="${esc(S.find)}" placeholder="Look one up, or type a new one" spellcheck="false" aria-label="Look up a word"></label>
      <div id="words">${words()}</div></section>
    <section class="tile row-x between"><button class="pill small" data-do="reset">Reset the rules</button><button class="pill small" data-do="log">Open data folder</button>
      <span class="mono soft">v${esc(S.version)}</span></section>
  </div>`;
}

export function words(): string {
  const s = S.settings!, find = S.find.trim().toLowerCase();
  const where = (w: Word) => { const g = groupOf(w.group), slot = g && g.slots.length > 1 ? g.slots.find((q) => q.id === w.slot) : null; return esc(g ? g.name + (slot ? ` / ${slot.label}` : "") : "Guide track"); };
  const row = (w: Word, act: string, label: string, off = false) => `<div class="set"><span><b class="${off ? "struck" : ""}">${esc(w.text)}</b> <span class="mono soft">${where(w)}</span></span>
    <button class="pill small" data-do="${act}" data-id="${esc(w.text)}">${label}</button></div>`;
  const mine = s.words.filter((w) => w.text.includes(find));
  const known = find ? S.words.filter((w) => w.text.includes(find) && !s.words.some((m) => m.text === w.text)).sort((a, b) => a.text.length - b.text.length).slice(0, 12) : [];
  return mine.map((w) => row(w, "forget", "Forget")).join("")
    + known.map((w) => { const off = s.muted_words.includes(w.text); return row(w, "mute", off ? "Use" : "Ignore", off); }).join("")
    + (find ? `<p class="mono soft">Always put “${esc(find)}” in</p><div class="row-x wrap">${s.groups.map((g) =>
      `<button class="pill small teach" style="${paint(g.color)}" data-do="teach" data-id="${esc(g.id)}">${esc(g.name)}</button>`).join("")}</div>` : "");
}

/** Over whatever page is up. */
export const over = () => S.dialog ? `<section class="tile hot" role="alert"><h1>Pro Tools needs an answer</h1><p>It's showing “${esc(S.dialog)}”. Answer that window and I'll carry on.</p></section>`
  : S.how ? how() : sheet();
const sheet = () => S.sheet ? `<section class="tile" role="alertdialog" aria-modal="true" aria-label="${esc(S.sheet.title)}"><h1>${esc(S.sheet.title)}</h1>
  <p>${esc(S.sheet.text)}</p>${go("sheet-yes", esc(S.sheet.yes), S.sheet.icon)}<button class="pill" data-do="sheet-no">Cancel</button></section>` : "";
