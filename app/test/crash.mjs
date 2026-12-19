// Live: kills the engine in the middle of a sort, then takes the way back. Sandbox copies only, see live.mjs.
import { _electron } from "playwright-core";
import { execFileSync } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const data = mkdtempSync(join(tmpdir(), "pilot-live-"));
const app = await _electron.launch({ executablePath: "node_modules/electron/dist/electron.exe", args: ["."],
  env: { ...process.env, PILOT_USER_DATA: data, PILOT_DATA: data, PILOT_SANDBOX: resolve("../Sessions/_sandbox") } });
const w = await app.firstWindow(), button = (name) => w.getByRole("button", { name });
w.setDefaultTimeout(90_000);
await button(/Clean it up|Tidy it again/).click();
await w.waitForTimeout(6000);
const skip = button(/Leave (it|them) at the bottom/);
await (await skip.count() ? skip : button("Sort it")).click();
await w.waitForFunction(() => Number(document.querySelector("#pc")?.textContent) >= 35);
console.log("killing the engine at", await w.locator("#pc").textContent(), "%:", await w.locator("#what").textContent());
const pid = await app.evaluate(() => process.pid);
execFileSync("powershell", ["-NoProfile", "-Command", `Get-CimInstance Win32_Process -Filter "ParentProcessId=${pid}" | ? { $_.Name -match 'python|ptpilot-engine' } | % { taskkill /T /F /PID $_.ProcessId }`]);
await w.getByRole("heading", { name: "Turbulence" }).waitFor();
console.log(await w.locator(".under").textContent());
await button("Back to my original").click();
await button(/^Redo|Clean it up/).first().waitFor();
console.log("now open:", await w.locator("h1").textContent());
await app.close();
