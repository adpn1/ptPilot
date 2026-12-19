// Draws the installer's pictures from the mascot: installerSidebar.bmp (164x314), installerHeader.bmp (150x57)
// and icon.png. Run: npx electron assets/installer-art.cjs
const { app, BrowserWindow } = require("electron");
const { buildSync } = require("esbuild");
const { readFileSync, writeFileSync } = require("node:fs");
const { join } = require("node:path");
app.disableHardwareAcceleration();
app.on("window-all-closed", () => {}); // one window per picture: don't quit between them
const preview = process.argv.find((a) => a.startsWith("--preview="))?.slice(10); // optional folder for PNG copies

// A data: page can't load local files, so the fonts go in as data too.
const font = (f) => `url(data:font/woff2;base64,${readFileSync(join(__dirname, "../node_modules", f)).toString("base64")})`;
const css = `@font-face { font-family: A; src: ${font("@fontsource-variable/archivo/files/archivo-latin-wght-normal.woff2")}; font-weight: 100 900; }
@font-face { font-family: M; src: ${font("@fontsource/space-mono/files/space-mono-latin-400-normal.woff2")}; }
.shut,.joy,.zzz,.sweat,.cans{display:none} body{margin:0} svg{overflow:visible; display:block}
.side{width:164px;height:314px;background:#f9dfa0;display:flex;flex-direction:column;justify-content:space-between;padding:18px 14px 16px;box-sizing:border-box;overflow:hidden;position:relative}
.side b{font:800 30px/1 A;letter-spacing:-1px;color:#0b0b0b} .side i{font:400 9px/1.35 M;font-style:normal;text-transform:uppercase;color:#0b0b0b;opacity:.7}
.side .face{position:absolute;left:8px;top:92px} .side .dot{position:absolute;width:150px;height:150px;border-radius:50%;background:#f04e23;opacity:.12;left:30px;top:96px}
.head{width:150px;height:57px;background:#fff;display:flex;align-items:center;justify-content:flex-end;gap:6px;padding-right:8px;box-sizing:border-box}
.head b{font:800 20px/1 A;letter-spacing:-.6px;color:#0b0b0b}`;

/** 24-bit bottom-up BMP from Electron's BGRA bitmap: what NSIS wants. */
function bmp(img) {
  const { width: w, height: h } = img.getSize(), px = img.toBitmap(), row = Math.ceil((w * 3) / 4) * 4;
  const out = Buffer.alloc(54 + row * h);
  out.write("BM", 0); out.writeUInt32LE(out.length, 2); out.writeUInt32LE(54, 10); out.writeUInt32LE(40, 14);
  out.writeInt32LE(w, 18); out.writeInt32LE(h, 22); out.writeUInt16LE(1, 26); out.writeUInt16LE(24, 28); out.writeUInt32LE(row * h, 34);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const s = (y * w + x) * 4, d = 54 + (h - 1 - y) * row + x * 3;
    out[d] = px[s]; out[d + 1] = px[s + 1]; out[d + 2] = px[s + 2];
  }
  return out;
}

async function shoot(html, w, h, scale = 1) {
  const win = new BrowserWindow({ width: w, height: h, show: false, frame: false, transparent: true, webPreferences: { offscreen: true, zoomFactor: scale } });
  await win.loadURL("data:text/html," + encodeURIComponent(html));
  await win.webContents.executeJavaScript("document.fonts.ready.then(() => 1)");
  await new Promise((r) => setTimeout(r, 400));
  const shot = await win.webContents.capturePage({ x: 0, y: 0, width: w, height: h });
  win.destroy();
  return shot.resize({ width: w, height: h, quality: "best" });
}

app.whenReady().then(async () => {
  const js = buildSync({ entryPoints: [join(__dirname, "../src/ui/mascot.ts")], bundle: true, write: false, format: "iife", globalName: "M" }).outputFiles[0].text;
  const page = (body) => `<style>${css}</style>${body}<script>${js};document.querySelectorAll("[data-m]").forEach((e) => e.innerHTML = M.pilot("idle", +e.dataset.m))</script>`;
  const save = (name, img) => { writeFileSync(join(__dirname, `${name}.bmp`), bmp(img)); if (preview) writeFileSync(join(preview, `${name}.png`), img.toPNG()); };
  save("installerSidebar", await shoot(page(`<div class="side"><b>ptPilot</b><div class="dot"></div><div class="face" data-m="150"></div><i>Skip the cleanup.<br>Get to making music.</i></div>`), 164, 314));
  save("installerHeader", await shoot(page(`<div class="head"><b>ptPilot</b><span data-m="44"></span></div>`), 150, 57));
  const icon = `<style>${css} div{width:512px;height:512px;border-radius:112px;background:#efefef;display:grid;place-items:center;overflow:hidden}</style><div data-m="430"></div><script>${js};document.querySelector("[data-m]").innerHTML = M.pilot("idle", 430)</script>`;
  const ico = await shoot(icon, 512, 512);
  writeFileSync(join(__dirname, "icon.png"), ico.toPNG());
  if (preview) writeFileSync(join(preview, "icon.png"), ico.resize({ width: 128 }).toPNG());
  // Mac menu bar: black mascot on clear ("Template": macOS tints it). 16 px and 32 px.
  for (const [name, px] of [["trayTemplate.png", 16], ["trayTemplate@2x.png", 32]]) {
    const t = `<style>${css} body{background:transparent} div{width:${px}px;height:${px}px;filter:brightness(0)}</style><div data-m="${px}"></div><script>${js};document.querySelector("[data-m]").innerHTML = M.pilot("idle", ${px})</script>`;
    writeFileSync(join(__dirname, name), (await shoot(t, px, px)).toPNG());
  }
  app.exit(0);
});
