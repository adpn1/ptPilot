// The real app on the real Pro Tools. Only works on sessions inside Sessions/_sandbox: open a COPY there first.
//   node test/live.mjs <folder for pictures> [folder with stems]
import { _electron } from "playwright-core";
import { mkdirSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const out = process.argv[2], data = mkdtempSync(join(tmpdir(), "pilot-live-")), t0 = Date.now();
mkdirSync(out, { recursive: true });
const app = await _electron.launch({
  executablePath: process.env.PILOT_EXE ?? "node_modules/electron/dist/electron.exe", args: process.env.PILOT_EXE ? [] : ["."],
  env: { ...process.env, PILOT_USER_DATA: data, PILOT_DATA: data, PILOT_SANDBOX: resolve("../Sessions/_sandbox") },
});
const w = await app.firstWindow();
const log = (...a) => console.log(((Date.now() - t0) / 1000).toFixed(1) + "s", ...a), shot = (n) => w.screenshot({ path: join(out, n + ".png") });
w.on("pageerror", (e) => log("PAGE ERROR", e.message));
w.setDefaultTimeout(120_000);
const button = (name) => w.getByRole("button", { name });
const ended = () => Promise.race([w.locator(".win h1").waitFor(), w.getByText("Turbulence").waitFor()]);

log("window");
await button(/Clean it up|Tidy it again/).waitFor(); log("song:", await w.locator("h1").textContent()); await shot("live-1-home");
await button(/Clean it up|Tidy it again/).click(); await w.locator(".sec:not(.empty)").first().waitFor(); log("planned"); await w.waitForTimeout(1500); await shot("live-2-plan");
const ears = button(/^Listen to/);
if (await ears.count()) {
  await ears.click();
  for (let i = 0; await w.locator(".ear").count(); i++) {
    const name = await w.locator(".ear h1").textContent();
    await w.waitForFunction(() => document.querySelector(".wave:not(.off)") || document.body.textContent.includes("Nothing to hear"));
    log("card", name, "|", await w.locator(".ear .between .mono").last().textContent());
    if (i < 3) await shot(`live-3-card${i}`);
    const guess = w.locator(".pick.guess");
    if (await guess.count()) { await guess.click(); if (await w.locator(".pick.slim").count()) await w.keyboard.press("0"); } else await w.keyboard.press("0");
    await w.waitForFunction((n) => document.querySelector(".ear h1")?.textContent !== n, name);
  }
}
await shot("live-4-ready");
await button("Sort it").click(); await w.waitForTimeout(6000); await shot("live-5-work"); await ended(); await w.waitForTimeout(400); await shot("live-6-done");
log("finished:", (await w.locator("#page").innerText()).replace(/\n+/g, " | "));
await button(/^Undo/).click(); await w.waitForTimeout(3500); await shot("live-7a-undoing"); await button(/^Redo/).waitFor(); log("undone:", await w.locator("h1").textContent()); await shot("live-7-undone");
await button(/^Redo/).click(); await button(/^Undo/).waitFor(); log("redone:", await w.locator("h1").textContent());

if (process.argv[3]) { // a new song from stems, with another song still open
  const dirs = [resolve(process.argv[3]), resolve("../Sessions/_sandbox/tmp_limits")];
  await app.evaluate(({ dialog }, d) => { dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [d.shift()] }); }, dirs);
  await button("New song from stems").click();
  await w.locator(".sec:not(.empty)").first().waitFor(); await w.waitForTimeout(1500);
  await w.locator("[data-field=name]").fill("Live " + Date.now() % 100000);
  await w.locator("[data-do=place]").click(); await w.waitForTimeout(300); await shot("live-8-stems");
  const guess = button(/^Guess/);
  if (await guess.count()) { await guess.click(); await w.waitForTimeout(1500); }
  const skip = button(/^Leave (it|them) at the bottom/);
  await (await skip.count() ? skip : button("Build the song")).click();
  await button("Save and close it").waitFor(); await shot("live-9-sheet"); await button("Save and close it").click();
  await w.locator(".fly").waitFor(); await ended(); await w.waitForTimeout(400); await shot("live-10-built");
  log("built:", (await w.locator("#page").innerText()).replace(/\n+/g, " | "));
}
await app.close();
