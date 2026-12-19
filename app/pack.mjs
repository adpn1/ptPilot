// Engine + app -> app/release/ptPilot-Setup-<version>.exe. `npm run pack`. Every download stays inside this folder.
import { execSync } from "node:child_process";
import { resolve } from "node:path";

const env = { ...process.env, ELECTRON_BUILDER_CACHE: resolve("build/cache"), CSC_IDENTITY_AUTO_DISCOVERY: "false" };
const run = (cmd, cwd = ".") => execSync(cmd, { stdio: "inherit", cwd, env });
if (!process.argv.includes("--keep-engine")) run("uv run --with pyinstaller python scripts/pack_engine.py", "..");
run("npm run check");
run("npm run build");
run(process.platform === "darwin" ? "npx electron-builder --mac --publish never" : "npx electron-builder --win --x64 --publish never");
