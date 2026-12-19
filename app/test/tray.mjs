// "Open with Pro Tools": closing hides the window, and it comes back when Pro Tools starts answering. A stand-in server plays Pro Tools,
// so run this while Pro Tools is closed. Nothing is added to Windows startup: that only happens in the installed app.
import assert from "node:assert/strict";
import { createServer } from "node:net";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { _electron } from "playwright-core";

const data = mkdtempSync(join(tmpdir(), "pilot-tray-"));
const app = await _electron.launch({ executablePath: "node_modules/electron/dist/electron.exe", args: ["."], env: { ...process.env, PILOT_USER_DATA: data, PILOT_DATA: data } });
const w = await app.firstWindow(), seen = () => app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].isVisible());
await w.getByText("Pro Tools is closed").waitFor();
await w.getByRole("button", { name: "Settings" }).click();
await w.getByRole("switch", { name: /Open with Pro Tools/ }).click();
await w.getByRole("switch", { name: /Open with Pro Tools/, checked: true }).waitFor();
await w.waitForTimeout(5000);
await w.getByRole("button", { name: "Close" }).click();
await new Promise((r) => setTimeout(r, 500));
assert.equal(await seen(), false);
const fake = createServer((s) => s.destroy()).listen(31416, "127.0.0.1");
await new Promise((r) => setTimeout(r, 6000));
assert.equal(await seen(), true);
assert.equal(await app.evaluate(({ app }) => app.getLoginItemSettings().openAtLogin), false);
fake.close();
console.log("tray ok");
await app.evaluate(({ app }) => app.quit()).catch(() => {});
