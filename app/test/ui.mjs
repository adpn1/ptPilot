// Drives the real app on the made-up song (no Pro Tools needed). npm test
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test, before, after } from "node:test";
import { _electron } from "playwright-core";

const exe = process.env.PILOT_EXE; // set it to test the packaged app
const data = mkdtempSync(join(tmpdir(), "pilot-ui-"));
let app, w;
const errors = [];
const button = (name) => w.getByRole("button", { name });
const names = (group) => w.locator(`.sec[data-group=${group}] .track .nm`).allTextContents();
/** Drag by hand: dragTo() scrolls halfway and grabs the wrong row. `dy`: how far into the target to let go. */
async function drag(from, to, dy = 15) {
  const a = await from.boundingBox(), b = await to.boundingBox();
  await w.mouse.move(a.x + 60, a.y + 12);
  await w.mouse.down();
  await w.mouse.move(a.x + 70, a.y + 20, { steps: 3 });
  await w.mouse.move(b.x + 80, b.y + dy, { steps: 5 });
  await w.mouse.up();
}

/** 0.2 s of a 220 Hz tone as a 16-bit mono WAV. */
function wav(path) {
  const n = 8820, b = Buffer.alloc(44 + n * 2);
  b.write("RIFF", 0); b.writeUInt32LE(36 + n * 2, 4); b.write("WAVEfmt ", 8); b.writeUInt32LE(16, 16); b.writeUInt16LE(1, 20); b.writeUInt16LE(1, 22);
  b.writeUInt32LE(44100, 24); b.writeUInt32LE(88200, 28); b.writeUInt16LE(2, 32); b.writeUInt16LE(16, 34); b.write("data", 36); b.writeUInt32LE(n * 2, 40);
  for (let i = 0; i < n; i++) b.writeInt16LE(Math.sin(i * 220 * 2 * Math.PI / 44100) * 12000, 44 + i * 2);
  writeFileSync(path, b);
}

before(async () => {
  app = await _electron.launch({
    executablePath: exe ?? (process.platform === "darwin" ? "node_modules/electron/dist/Electron.app/Contents/MacOS/Electron" : "node_modules/electron/dist/electron.exe"), args: exe ? ["--demo"] : [".", "--demo"], env: { ...process.env, PILOT_USER_DATA: data },
  });
  w = await app.firstWindow();
  w.setDefaultTimeout(12_000);
  w.on("pageerror", (e) => errors.push(e.message));
  w.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
});
after(async () => { await app?.close(); });

test("home shows the open song", async () => {
  await button("Clean it up").waitFor();
  assert.equal(await w.locator("h1").textContent(), "Late Night Idea 7");
  assert.equal(await w.evaluate(() => typeof window.require + typeof window.process), "undefinedundefined");
});

test("how it works: a sheet that opens and closes", async () => {
  await w.getByText("Curious how it works?").click();
  await w.getByRole("dialog", { name: "How it works" }).waitFor();
  await w.keyboard.press("Escape");
  await w.getByRole("dialog").waitFor({ state: "detached" });
});

test("the mess falls into groups, in the user's order", async () => {
  await button("Clean it up").click();
  await w.locator(".sec:not(.empty)").first().waitFor();
  assert.deepEqual(await w.locator(".sec:not(.empty)").evaluateAll((s) => s.map((x) => x.dataset.group)), ["vocals", "melodies", "bass", "drums", "sfx", "unsorted", "mix"]);
  const drums = await names("drums");
  assert.deepEqual(drums.filter((n) => ["kick_FINAL2", "clap layer", "open hat", "shaker loop"].includes(n)), ["kick_FINAL2", "clap layer", "open hat", "shaker loop"]);
  assert.deepEqual((await names("mix")).slice(-3), ["MIX BUS", "Master 1", "Print"]); // the master, then the print, last
});

test("drag a track to another group, then Ctrl+Z", async () => {
  await w.waitForTimeout(1300); // the fall-in animation
  await drag(w.locator(".track[data-key='Lead Vox']"), w.locator(".sec[data-group=melodies] .cap"));
  await w.waitForFunction(() => document.querySelector(".sec[data-group=melodies] [data-key='Lead Vox']"));
  await w.keyboard.press("Control+z");
  await w.waitForFunction(() => document.querySelector(".sec[data-group=vocals] [data-key='Lead Vox']"));
  assert.equal(await button("Undo last change").count(), 0);
});

test("this song only: order inside a folder, folder order, color, then undo", async () => {
  await drag(w.locator(".track[data-key='BGV stack']"), w.locator(".track[data-key='01 vox dbl L']"), 4);
  await w.waitForFunction(() => document.querySelector(".sec[data-group=vocals] .track .nm").textContent === "BGV stack");
  await drag(w.locator(".cap[data-sec=melodies]"), w.locator(".sec[data-group=vocals] .cap"), 4);
  await w.waitForFunction(() => document.querySelector(".sec:not(.empty)").dataset.group === "melodies");
  await w.getByLabel("Drums color, this song only").evaluate((el) => { el.value = "#00b3a4"; el.dispatchEvent(new Event("change", { bubbles: true })); });
  const teal = (want) => (getComputedStyle(document.querySelector(".sec[data-group=drums] .track .chip")).backgroundColor === "rgb(32, 196, 136)") === want; // #00b3a4 snaps to Pro Tools #20C488;
  await w.waitForFunction(teal, true);
  const saved = await w.evaluate(async () => (await window.pilot.ask("get_settings")).result.settings);
  assert.equal(saved.groups[0].id, "vocals"); // the house rules stay as they were
  for (const [done, arg] of [[teal, false], [() => document.querySelector(".sec:not(.empty)").dataset.group === "vocals"],
    [() => document.querySelector(".sec[data-group=vocals] .track .nm").textContent === "01 vox dbl L"]]) {
    await w.keyboard.press("Control+z");
    await w.waitForFunction(done, arg);
  }
});

test("guess them for me, then undo", async () => {
  await button("Guess them for me").click();
  await w.waitForFunction(() => document.querySelector(".sec[data-group=bass] [data-key='Audio 14']"));
  assert.match(await w.locator("[data-key='Audio 14']").textContent(), /my guess/);
  await button("Undo last change").click();
  await button(/Listen to 3 mysteries/).waitFor();
});

test("delete a mystery track from its card, then bring it back", async () => {
  await w.locator(".track[data-key='Audio 14']").click();
  await w.getByRole("heading", { name: "Audio 14" }).waitFor();
  await w.keyboard.press("Delete");
  await button("Delete it").click();
  await w.locator(".back-in", { hasText: "Audio 14" }).waitFor();
  assert.equal(await w.locator(".sec .track[data-key='Audio 14']").count(), 0);
  await w.locator(".back-in", { hasText: "Audio 14" }).click();
  await w.locator(".sec[data-group=unsorted] .track[data-key='Audio 14']").waitFor();
});

test("mystery tracks: hear, pick with keys, leave one", async () => {
  await button(/Listen to 3 mysteries/).click();
  await w.locator(".wave:not(.off)").waitFor();
  assert.match(await w.locator(".ear").textContent(), /Audio 14.*Sounds like Bass/s);
  await w.keyboard.press("3");
  await w.getByRole("heading", { name: "Audio 7_02" }).waitFor();
  await w.locator(".wave:not(.off)").waitFor();
  await w.keyboard.press("1");
  await w.getByRole("heading", { name: "New Track 12" }).waitFor();
  await w.keyboard.press("4");
  await button(/Perc/).waitFor();
  await w.keyboard.press("6");
  await button("Sort it").waitFor();
  assert.ok((await names("bass")).includes("Audio 14") && (await names("vocals")).includes("Audio 7_02") && (await names("drums")).includes("New Track 12"));
});

test("sort, undo, redo", async () => {
  await button("Sort it").click();
  await w.getByRole("progressbar").waitFor();
  await app.evaluate(({ dialog }) => { dialog.showMessageBox = async (_w, o) => { globalThis.told = o.message; return { response: 0 }; }; });
  await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].close()); // closing halfway would leave a half-made copy (Mac has no Close button of ours)
  await w.waitForTimeout(300);
  assert.equal(await app.evaluate(() => globalThis.told), "Still working on your song");
  await w.getByRole("heading", { name: "Sorted." }).waitFor();
  await button("Undo, back to the original").click();
  await button(/^Redo/).waitFor();
  assert.equal(await w.locator("h1").textContent(), "Late Night Idea 7");
  await button(/^Redo/).click();
  await button(/^Undo/).waitFor();
  assert.equal(await w.locator("h1").textContent(), "Late Night Idea 7 (ptPilot)");
});

test("house rules: order, color, switch, a taught word, reset", async () => {
  await button("Settings").click();
  await button("Move Drums up").click();
  await w.waitForFunction(() => document.querySelectorAll(".grp input[type=text]")[2].value === "Drums");
  await w.getByLabel("Color of Drums").evaluate((el) => { el.value = "#00aaff"; el.dataset.old = "1"; el.dispatchEvent(new Event("change", { bubbles: true })); });
  // The save draws the page again: wait for that, or the next change lands on an input that is already gone.
  await w.waitForFunction(() => !document.querySelector("[aria-label='Color of Drums']").dataset.old);
  await w.getByLabel("Color of Mix").evaluate((el) => { el.value = "#ff0000"; el.dispatchEvent(new Event("change", { bubbles: true })); });
  await button("Sub-preferences for Drums").click();
  await button("Move Hi-hat up").click();
  await w.waitForFunction(() => document.querySelector(".slotx b").textContent === "Hi-hat");
  await w.getByRole("switch", { name: /Put groups in folders/ }).click();
  await w.getByRole("switch", { name: /Put groups in folders/, checked: false }).waitFor();
  await w.getByLabel("Look up a word").fill("zorp");
  await w.locator(".teach", { hasText: "Vocals" }).click();
  await button("Forget").waitFor();
  const saved = await w.evaluate(async () => (await window.pilot.ask("get_settings")).result.settings);
  assert.equal(saved.groups[2].color, "#27C1FD"); // #00aaff, snapped to a Pro Tools color
  assert.equal(saved.groups[2].slots[0].id, "hihat");
  assert.equal(saved.mix_color, "#BC000D"); // #ff0000, snapped
  assert.deepEqual(saved.words, [{ text: "zorp", group: "vocals", slot: "vocals" }]);
  assert.equal(saved.use_folders, false);
  await button("Reset the rules").click();
  await w.locator("#over .go").click();
  await w.getByRole("switch", { name: /Put groups in folders/, checked: true }).waitFor();
  await w.keyboard.press("Escape");
  await button("New song from stems").waitFor();
});

test("new song from stems: drop files, close the open song, build", async () => {
  const dir = mkdtempSync(join(tmpdir(), "pilot-stems-"));
  for (const n of ["Kick", "Lead Vox", "Piano", "808", "Blorp"]) wav(join(dir, `Moon_${n}_120bpm.wav`));
  await app.evaluate(({ dialog }, d) => { dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [d] }); }, dir);
  await button("New song from stems").click();
  await w.locator(".sec:not(.empty)").first().waitFor();
  assert.deepEqual([await names("vocals"), await names("drums"), await names("bass")], [["Lead Vox"], ["Kick"], ["808"]]);
  await w.locator("[data-field=name]").fill("Moon");
  await w.getByText("Leave it at the bottom").click();
  await button("Save and close it").click();
  await w.locator(".fly", { hasText: "Building Moon" }).waitFor();
  await w.getByRole("heading", { name: "Ready." }).waitFor();
  assert.equal(await button(/^Undo/).count(), 0);
  assert.match(await w.locator("#page").innerText(), /120\s+BPM, by the file names/i);
  await button("Make music").click();
  await w.getByRole("heading", { name: "Moon" }).waitFor();
});

test("the engine dying is survivable", async () => {
  const main = await app.evaluate(() => process.pid);
  const list = () => process.platform === "win32"
    ? execFileSync("powershell", ["-NoProfile", "-Command",
      `Get-CimInstance Win32_Process -Filter "ParentProcessId=${main}" | Where-Object { $_.Name -match 'python|ptpilot-engine' } | ForEach-Object ProcessId`]).toString()
    : (() => { try { return execFileSync("pgrep", ["-P", String(main), "-f", "ptpilot.service|ptpilot-engine"]).toString(); } catch { return ""; } })();
  const kids = () => list().trim().split(/\s+/).filter(Boolean).map(Number);
  const [pid] = kids();
  assert.ok(pid);
  process.kill(pid);
  await w.waitForTimeout(3000);
  assert.ok(kids()[0] && kids()[0] !== pid);
  await button("Clean it up").waitFor(); // a fresh engine is back at the start
});

test("fits the smallest window, and no page errors", async () => {
  await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].setSize(400, 600));
  await w.waitForTimeout(300);
  for (const act of [null, "Settings"]) {
    if (act) await button(act).click();
    const wide = await w.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    assert.ok(wide <= 0, `${act ?? "home"} is ${wide}px too wide`);
  }
  assert.deepEqual(errors, []);
});
