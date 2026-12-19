import { contextBridge, ipcRenderer, webUtils } from "electron";
import type { Bridge } from "./types";

const bridge: Bridge = {
  ask: (what, args) => ipcRenderer.invoke("ask", what, args),
  on: (listener) => { ipcRenderer.on("helper", (_e, msg) => listener(msg)); },
  onCursor: (listener) => { ipcRenderer.on("cursor", (_e, p) => listener(p.x, p.y)); },
  pickFolder: (title) => ipcRenderer.invoke("pickFolder", title),
  pathOf: (file) => webUtils.getPathForFile(file),
  demo: (on) => ipcRenderer.invoke("demo", on),
  isDemo: () => ipcRenderer.invoke("isDemo"),
  applySwitches: (s) => ipcRenderer.send("switches", s),
  window: (action) => ipcRenderer.send("window", action),
  openData: () => ipcRenderer.send("openData"),
  version: () => ipcRenderer.invoke("version"),
};
contextBridge.exposeInMainWorld("pilot", bridge);
