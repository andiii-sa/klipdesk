const { contextBridge, ipcRenderer } = require("electron");

function resolveApiPort(argv = process.argv, env = process.env) {
  if (Array.isArray(argv)) {
    for (const arg of argv) {
      if (typeof arg === "string" && arg.startsWith("--klipdesk-api-port=")) {
        const raw = arg.slice("--klipdesk-api-port=".length).trim();
        if (/^\d+$/.test(raw)) {
          const port = Number(raw);
          if (port >= 1 && port <= 65535) {
            return String(port);
          }
        }
      }
    }
  }

  const envPort = env && typeof env.KLIPDESK_API_PORT === "string" ? env.KLIPDESK_API_PORT.trim() : "";
  if (/^\d+$/.test(envPort)) {
    const port = Number(envPort);
    if (port >= 1 && port <= 65535) {
      return String(port);
    }
  }

  return "8000";
}

function resolveAppVersion(argv = process.argv) {
  if (Array.isArray(argv)) {
    for (const arg of argv) {
      if (typeof arg === "string" && arg.startsWith("--klipdesk-app-version=")) {
        const raw = arg.slice("--klipdesk-app-version=".length).trim();
        if (raw) return raw;
      }
    }
  }
  return "1.2.0";
}

const apiPort = resolveApiPort();
const appVersion = resolveAppVersion();

contextBridge.exposeInMainWorld("klipdeskDesktop", {
  isDesktop: true,
  platform: process.platform,
  version: appVersion,
  apiBaseUrl: `http://127.0.0.1:${apiPort}`,
  pickVideoFile: () => ipcRenderer.invoke("klipdesk:pick-video-file"),
  pickAudioFile: () => ipcRenderer.invoke("klipdesk:pick-audio-file"),
  pickFolder: () => ipcRenderer.invoke("klipdesk:pick-folder"),
  checkUpdates: () => ipcRenderer.invoke("klipdesk:check-updates"),
  getRuntimeInfo: () => ipcRenderer.invoke("klipdesk:get-runtime-info"),
  setYouTubeApiKey: (key) => ipcRenderer.invoke("klipdesk:set-youtube-api-key", key),
  testYouTubeApiKey: () => ipcRenderer.invoke("klipdesk:test-youtube-api-key"),
  refreshViralRadar: (radar) => ipcRenderer.invoke("klipdesk:refresh-viral-radar", radar),
  decryptSecret: (payload) => ipcRenderer.invoke("klipdesk:decrypt-secret", payload),
  revealInFinder: (filePath) => ipcRenderer.invoke("klipdesk:reveal-in-finder", filePath),
  revealFile: (filePath) => ipcRenderer.invoke("klipdesk:reveal-in-finder", filePath),
  openExternal: (url) => ipcRenderer.invoke("klipdesk:open-external", url),
  openLogsFolder: () => ipcRenderer.invoke("klipdesk:open-logs-folder"),
  onMenuAction: (callback) => {
    if (typeof callback !== "function") return () => {};
    const handler = (_event, action) => callback(action);
    ipcRenderer.on("klipdesk:menu-action", handler);
    return () => ipcRenderer.removeListener("klipdesk:menu-action", handler);
  },
  onBackendStatus: (callback) => {
    if (typeof callback !== "function") return () => {};
    const handler = (_event, status) => callback(status);
    ipcRenderer.on("klipdesk:backend-status", handler);
    return () => ipcRenderer.removeListener("klipdesk:backend-status", handler);
  },
});
