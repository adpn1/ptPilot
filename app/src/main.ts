import { app, BrowserWindow, dialog, ipcMain, Menu, nativeImage, screen, shell, systemPreferences, Tray } from "electron";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { connect } from "node:net";
import { join } from "node:path";
import { Helper } from "./helper";
import type { HelperEvent } from "./types";

const PRO_TOOLS_PORT = 31416;
const hiddenStart = process.argv.includes("--hidden");
const mac = process.platform === "darwin";
let demo = process.argv.includes("--demo");
let win: BrowserWindow | null = null;
let tray: Tray | null = null;
let quitting = false;
let working = 0; // jobs that must not be cut off

// ptPilot never goes online. Without this a separate network process starts first, and some antivirus tools make every start cost seconds.
app.commandLine.appendSwitch("enable-features", "NetworkServiceInProcess2");
if (process.env.PILOT_USER_DATA) app.setPath("userData", process.env.PILOT_USER_DATA); // UI tests
else app.setPath("userData", join(app.getPath("appData"), "ptPilot")); // same folder the helper uses
if (!app.requestSingleInstanceLock()) app.exit(0);

const data = app.getPath("userData");
const placeFile = join(data, "window.json");
const icon = () => nativeImage.createFromPath(join(__dirname, "icon.png"));

function engine() {
  const exe = process.platform === "win32" ? ".exe" : "";
  if (app.isPackaged) return { file: join(process.resourcesPath, "engine", `ptpilot-engine${exe}`), args: [] };
  const root = join(app.getAppPath(), "..");
  const python = process.platform === "win32" ? join(root, ".venv", "Scripts", "python.exe") : join(root, ".venv", "bin", "python");
  return { file: python, args: ["-m", "ptpilot.service"], cwd: root, env: { PYTHONPATH: join(root, "src") } };
}
const helper = new Helper(engine(), (e: HelperEvent) => win?.webContents.send("helper", e));
const startHelper = () => (demo ? helper.start(["--demo"], join(data, "demo")) : helper.start([], process.env.PILOT_DATA ?? data));

function place(): { x?: number; y?: number; width: number; height: number } {
  const size = { width: 480, height: 800 };
  try {
    const p = JSON.parse(readFileSync(placeFile, "utf8"));
    const seen = screen.getAllDisplays().some(({ workArea: a }) =>
      p.x < a.x + a.width - 80 && p.x + p.width > a.x + 80 && p.y >= a.y - 10 && p.y < a.y + a.height - 80);
    if (seen && p.width >= 400 && p.height >= 600) return p;
  } catch { /* first start */ }
  return { width: size.width, height: Math.min(size.height, screen.getPrimaryDisplay().workArea.height - 20) };
}

function open(): void {
  win = new BrowserWindow({
    ...place(), minWidth: 400, minHeight: 600, backgroundColor: "#000000", show: false, title: "ptPilot", icon: icon(),
    // Mac keeps its own red/yellow/green buttons over our top bar; Windows gets ours (views.ts bar()).
    ...(mac ? { titleBarStyle: "hidden" as const, trafficLightPosition: { x: 16, y: 20 } } : { frame: false }),
    webPreferences: { preload: join(__dirname, "preload.js"), contextIsolation: true, sandbox: true, nodeIntegration: false, spellcheck: false },
  });
  win.loadFile(join(__dirname, "ui", "index.html"));
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  win.webContents.on("will-navigate", (e) => e.preventDefault());
  win.once("ready-to-show", () => { if (!hiddenStart) win?.show(); });
  win.on("close", (e) => {
    try { mkdirSync(data, { recursive: true }); writeFileSync(placeFile, JSON.stringify(win!.getBounds())); } catch { /* not worth a message */ }
    if (working) {
      e.preventDefault();
      quitting = false;
      dialog.showMessageBox(win!, { type: "info", title: "ptPilot", message: "Still working on your song", detail: "Give it a moment. Closing now would leave the copy half done.", buttons: ["OK"] });
      return;
    }
    if (tray && !quitting) { e.preventDefault(); win?.hide(); }
  });
  win.on("closed", () => { win = null; });
}

/** The page only hears the mouse inside the window. This tells it where the cursor is everywhere else, for the pilot's eyes. */
let lastCursor = "";
setInterval(() => {
  if (!win || !win.isVisible() || win.isMinimized()) return;
  const p = screen.getCursorScreenPoint(), b = win.getContentBounds(), at = { x: p.x - b.x, y: p.y - b.y };
  if (`${at.x},${at.y}` !== lastCursor) { lastCursor = `${at.x},${at.y}`; win.webContents.send("cursor", at); }
}, 50);

function show(): void {
  if (!win) open();
  if (win!.isMinimized()) win!.restore();
  win!.show();
}

/** Wait in the tray, come out when Pro Tools opens. */
let proToolsUp: boolean | null = null;
let watch: NodeJS.Timeout | null = null;
function waitForProTools(on: boolean): void {
  if (app.isPackaged && !process.env.PILOT_USER_DATA) app.setLoginItemSettings({ openAtLogin: on, args: ["--hidden"] });
  if (on === !!tray) return;
  if (!on) {
    tray?.destroy();
    tray = null;
    if (watch) clearInterval(watch);
    watch = null;
    return;
  }
  // Mac's menu bar wants a black-and-clear "Template" picture, which it tints itself.
  tray = new Tray(mac ? nativeImage.createFromPath(join(__dirname, "trayTemplate.png")) : icon().resize({ width: 16, height: 16 }));
  tray.setToolTip("ptPilot is waiting for Pro Tools");
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: "Open ptPilot", click: show },
    { label: "Quit", click: () => { quitting = true; app.quit(); } },
  ]));
  tray.on("click", show);
  watch = setInterval(() => {
    const socket = connect({ port: PRO_TOOLS_PORT, host: "127.0.0.1", timeout: 800 });
    const answer = (up: boolean) => {
      socket.destroy();
      if (up && proToolsUp === false) show();
      proToolsUp = up;
    };
    socket.once("connect", () => answer(true)).once("error", () => answer(false)).once("timeout", () => answer(false));
  }, 4000);
}

const LONG = new Set(["sort", "build", "switch", "close_song"]);
ipcMain.handle("ask", async (_e, what: string, args?: object) => {
  if (!LONG.has(what)) return helper.ask(String(what), args);
  working++;
  try { return await helper.ask(what, args); } finally { working--; }
});
ipcMain.handle("pickFolder", async (_e, title: string) => {
  const r = await dialog.showOpenDialog(win!, { title, properties: ["openDirectory", "createDirectory"] });
  return r.canceled ? null : r.filePaths[0];
});
ipcMain.handle("demo", (_e, on: boolean) => { demo = on; startHelper(); });
ipcMain.handle("isDemo", () => demo);
ipcMain.handle("version", () => app.getVersion());
ipcMain.on("switches", (_e, s) => { win?.setAlwaysOnTop(!!s.always_on_top); waitForProTools(!!s.open_with_pro_tools && !demo); });
ipcMain.on("window", (_e, action) => { if (action === "minimize") win?.minimize(); else if (action === "close") win?.close(); });
ipcMain.on("openData", () => { if (existsSync(data)) shell.openPath(data); });

app.on("second-instance", show);
app.on("before-quit", () => { quitting = true; });
app.on("will-quit", () => helper.stop());
app.on("window-all-closed", () => app.quit());
app.whenReady().then(() => {
  startHelper();
  open();
  // Pop-ups in Pro Tools are seen through Accessibility on Mac (dialogs.py). Asks once; the engine inherits the right.
  if (mac && !demo && !process.env.PILOT_USER_DATA) systemPreferences.isTrustedAccessibilityClient(true);
});
app.on("activate", () => { if (win) win.show(); else open(); }); // Mac: clicking the Dock icon
