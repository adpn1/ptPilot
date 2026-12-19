// Bundles src/ into dist/. `node build.mjs`
import { build } from "esbuild";
import { existsSync } from "node:fs";
import { cp, mkdir, rm } from "node:fs/promises";

await rm("dist", { recursive: true, force: true });
await mkdir("dist/ui", { recursive: true });
const common = { bundle: true, minify: true, logLevel: "warning" };
await build({ ...common, entryPoints: ["src/main.ts", "src/preload.ts"], outdir: "dist", platform: "node", format: "cjs", external: ["electron"], target: "node22" });
await build({ ...common, entryPoints: ["src/ui/app.ts", "src/ui/style.css"], outdir: "dist/ui", format: "iife", target: "chrome130", loader: { ".woff2": "file", ".woff": "file" }, assetNames: "[name]" });
await cp("src/ui/index.html", "dist/ui/index.html");
await cp("assets/icon.png", "dist/icon.png");
for (const f of ["trayTemplate.png", "trayTemplate@2x.png"]) if (existsSync(`assets/${f}`)) await cp(`assets/${f}`, `dist/${f}`); // Mac menu bar (not drawn yet)
