const { app, BrowserWindow, Menu, dialog, ipcMain, nativeTheme, safeStorage, shell } = require("electron");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const https = require("node:https");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");

app.setName("KlipDesk");

const ROOT_DIR = path.resolve(__dirname, "..");
const DEV_URL = process.env.KLIPDESK_DEV_URL || "";
const FRONTEND_DIST = app.isPackaged
  ? path.join(process.resourcesPath, "frontend-dist", "index.html")
  : path.join(ROOT_DIR, "frontend", "dist", "index.html");
const BACKEND_DIR = app.isPackaged
  ? path.join(process.resourcesPath, "backend")
  : path.join(ROOT_DIR, "backend");

const SAFE_STORAGE_PREFIX = "klipdesk-safe:v1:";
const FALLBACK_STORAGE_PREFIX = "klipdesk-plain:v1:";
let warnedSafeStorageUnavailable = false;

const LOG_DIR =
  process.platform === "darwin"
    ? path.join(os.homedir(), "Library", "Logs", "KlipDesk")
    : path.join(app.getPath("userData"), "logs");
const LOG_FILE = path.join(LOG_DIR, "klipdesk.log");
const LOG_ROTATED_FILE = path.join(LOG_DIR, "klipdesk.log.1");
const MAX_LOG_BYTES = 5 * 1024 * 1024; // 5 MB

const BACKEND_STOP_TIMEOUT_MS = 2500;
const BACKEND_RESTART_BACKOFF_MS = 1500;
const MAX_BACKEND_AUTO_RESTARTS = 1;

let logStream = null;
let mainWindow = null;
let backendProc = null;
let backendOwnedByElectron = false;
let backendReadyOnce = false;
let activeApiPort = 8000;

let isQuitting = false;
let quitCompleted = false;
let isStoppingBackend = false;
let stopBackendPromise = null;

let backendAutoRestartAttempts = 0;
let backendRestartTimer = null;
let isRestartingBackend = false;

function initLogger() {
  if (logStream) return;
  try {
    fs.mkdirSync(LOG_DIR, { recursive: true });
    if (fs.existsSync(LOG_FILE)) {
      const stat = fs.statSync(LOG_FILE);
      if (stat.size > MAX_LOG_BYTES) {
        try {
          fs.rmSync(LOG_ROTATED_FILE, { force: true });
          fs.renameSync(LOG_FILE, LOG_ROTATED_FILE);
        } catch {
          fs.truncateSync(LOG_FILE, 0);
        }
      }
    }
    logStream = fs.createWriteStream(LOG_FILE, { flags: "a", encoding: "utf8" });
    logStream.on("error", () => {
      // Avoid unhandled stream error crashing Electron
    });
  } catch {
    logStream = null;
  }
}

function closeLogger() {
  if (!logStream) return;
  const stream = logStream;
  logStream = null;
  try {
    stream.end();
  } catch {
    // Ignore close errors during shutdown
  }
}

function writeLog(level, source, message) {
  const line = `[${new Date().toISOString()}] [${level}] [${source}] ${message}\n`;
  if (logStream && !logStream.destroyed) {
    try {
      logStream.write(line);
    } catch {
      // Ignore write failures
    }
  }
  try {
    const out = level === "ERROR" || level === "WARN" ? process.stderr : process.stdout;
    if (out && out.writable) {
      out.write(line);
    }
  } catch {
    // Ignore EPIPE when launched from Finder without attached stdio
  }
}

function logInfo(message, source = "electron") {
  writeLog("INFO", source, message);
}

function logWarn(message, source = "electron") {
  writeLog("WARN", source, message);
}

function logError(message, source = "electron") {
  writeLog("ERROR", source, message);
}

function attachStreamLogger(stream, level, source) {
  if (!stream) return;
  let buffer = "";
  stream.on("data", (chunk) => {
    buffer += chunk.toString("utf8");
    const lines = buffer.split(/\r?\n/);
    buffer = lines.pop() ?? "";
    for (const line of lines) {
      if (line.length > 0) {
        writeLog(level, source, line);
      }
    }
  });
  stream.on("end", () => {
    if (buffer.length > 0) {
      writeLog(level, source, buffer);
      buffer = "";
    }
  });
}

function resolveDataDir() {
  if (app.isPackaged) {
    return path.join(app.getPath("userData"), "data");
  }
  return path.join(ROOT_DIR, "data");
}

function resolveBackendDir() {
  if (app.isPackaged) {
    if (fs.existsSync(BACKEND_DIR)) {
      return BACKEND_DIR;
    }
  }
  return path.join(ROOT_DIR, "backend");
}

function resolveFrontendDist() {
  if (app.isPackaged) {
    if (fs.existsSync(FRONTEND_DIST)) {
      return FRONTEND_DIST;
    }
    const legacyResourceDist = path.join(process.resourcesPath, "frontend", "dist", "index.html");
    if (fs.existsSync(legacyResourceDist)) {
      return legacyResourceDist;
    }
  }
  return path.join(ROOT_DIR, "frontend", "dist", "index.html");
}

function resolveBundledFfmpeg() {
  const candidateBinDirs = [
    app.isPackaged && process.resourcesPath ? path.join(process.resourcesPath, "vendor", "bin") : null,
    path.join(__dirname, "vendor", "bin"),
  ].filter(Boolean);

  for (const binDir of candidateBinDirs) {
    const ffmpegPath = path.join(binDir, "ffmpeg");
    if (fs.existsSync(ffmpegPath)) {
      const ffprobeCandidate = path.join(binDir, "ffprobe");
      return {
        binDir,
        ffmpegPath,
        ffprobePath: fs.existsSync(ffprobeCandidate) ? ffprobeCandidate : null,
      };
    }
  }
  return null;
}

function findSitePackagesDir(pythonHome) {
  const libDir = path.join(pythonHome, "lib");
  const preferred = path.join(libDir, "python3.12", "site-packages");
  if (fs.existsSync(preferred)) {
    return preferred;
  }
  try {
    const entries = fs.readdirSync(libDir, { withFileTypes: true });
    for (const entry of entries) {
      if (entry.isDirectory() && entry.name.startsWith("python3.")) {
        const sp = path.join(libDir, entry.name, "site-packages");
        if (fs.existsSync(sp)) {
          return sp;
        }
      }
    }
  } catch {
    // Ignore read errors
  }
  return null;
}

function resolveBundledPython() {
  const candidates = [
    app.isPackaged && process.resourcesPath ? path.join(process.resourcesPath, "vendor", "python-runtime") : null,
    !app.isPackaged && process.env.KLIPDESK_USE_BUNDLED_PYTHON === "1"
      ? path.join(__dirname, "vendor", "python-runtime")
      : null,
  ].filter(Boolean);

  for (const pythonHome of candidates) {
    const pythonBin = path.join(pythonHome, "bin", "python3");
    if (fs.existsSync(pythonBin)) {
      return {
        pythonHome,
        pythonBin,
        sitePackages: findSitePackagesDir(pythonHome),
      };
    }
  }
  return null;
}

function getRuntimeInfo() {
  const bundledFfmpeg = resolveBundledFfmpeg();
  const bundledPython = resolveBundledPython();
  const isStandalone = Boolean(bundledPython);
  return {
    version: app.getVersion(),
    isPackaged: app.isPackaged,
    mode: isStandalone ? "standalone" : "dev",
    runtime: isStandalone ? "standalone" : "dev",
    bundledFfmpeg: Boolean(bundledFfmpeg),
    bundledPython: Boolean(bundledPython),
    ffmpegPath: bundledFfmpeg ? bundledFfmpeg.ffmpegPath : null,
    ffprobePath: bundledFfmpeg ? bundledFfmpeg.ffprobePath : null,
    pythonPath: bundledPython ? bundledPython.pythonBin : null,
    platform: process.platform,
    arch: process.arch,
    apiPort: activeApiPort,
  };
}

function compareSemver(a, b) {
  const parse = (v) =>
    String(v || "0.0.0")
      .replace(/^v/i, "")
      .split("-")[0]
      .split(".")
      .map((n) => Number.parseInt(n, 10) || 0);
  const pa = parse(a);
  const pb = parse(b);
  for (let i = 0; i < Math.max(pa.length, pb.length, 3); i += 1) {
    const diff = (pa[i] || 0) - (pb[i] || 0);
    if (diff !== 0) return diff;
  }
  return 0;
}

function fetchJsonWithTimeout(rawUrl, timeoutMs = 4000) {
  return new Promise((resolve, reject) => {
    let parsed;
    try {
      parsed = new URL(rawUrl);
    } catch (err) {
      reject(err);
      return;
    }
    const client = parsed.protocol === "https:" ? https : http;
    const req = client.get(
      parsed,
      {
        headers: {
          "User-Agent": `KlipDesk/${app.getVersion()}`,
          Accept: "application/json",
        },
        timeout: timeoutMs,
      },
      (res) => {
        if (!res.statusCode || res.statusCode < 200 || res.statusCode >= 300) {
          res.resume();
          reject(new Error(`HTTP ${res.statusCode ?? "unknown"}`));
          return;
        }
        let body = "";
        res.on("data", (chunk) => {
          body += chunk;
        });
        res.on("end", () => {
          try {
            resolve(JSON.parse(body));
          } catch (err) {
            reject(err);
          }
        });
      },
    );
    req.on("error", reject);
    req.on("timeout", () => {
      req.destroy(new Error("Request timeout"));
    });
  });
}

async function checkForUpdates() {
  const runtimeInfo = getRuntimeInfo();
  const currentVersion = runtimeInfo.version;
  const checkedAt = new Date().toISOString();
  const updateUrl = (process.env.KLIPDESK_UPDATE_URL || "").trim();
  const defaultNotes =
    "KlipDesk v1.2.0: dukungan packaging mandiri macOS (FFmpeg & Python terbundel), pemantau folder otomatis (Watch Folder), dan peningkatan stabilitas desktop.";

  if (updateUrl && isSafeExternalUrl(updateUrl)) {
    try {
      const payload = await fetchJsonWithTimeout(updateUrl, 4000);
      const latestRaw = payload.version || payload.tag_name || currentVersion;
      const latestVersion = String(latestRaw).replace(/^v/i, "");
      const updateAvailable = compareSemver(latestVersion, currentVersion) > 0;
      const releaseUrl = isSafeExternalUrl(payload.url || payload.html_url)
        ? payload.url || payload.html_url
        : null;
      return {
        currentVersion,
        latestVersion,
        updateAvailable,
        status: updateAvailable ? "update-available" : "up-to-date",
        runtime: runtimeInfo.mode,
        bundledFfmpeg: runtimeInfo.bundledFfmpeg,
        bundledPython: runtimeInfo.bundledPython,
        releaseNotes: typeof payload.notes === "string" && payload.notes.trim()
          ? payload.notes.trim()
          : typeof payload.body === "string" && payload.body.trim()
            ? payload.body.trim()
            : defaultNotes,
        releaseUrl,
        checkedAt,
        message: updateAvailable
          ? `Pembaruan tersedia: KlipDesk v${latestVersion} (saat ini v${currentVersion}).`
          : `KlipDesk v${currentVersion} sudah menggunakan versi terbaru.`,
      };
    } catch (err) {
      logWarn(
        `Pengecekan pembaruan online tidak tersedia (offline/jaringan): ${err instanceof Error ? err.message : String(err)}`,
        "updater",
      );
      return {
        currentVersion,
        latestVersion: currentVersion,
        updateAvailable: false,
        status: "offline",
        runtime: runtimeInfo.mode,
        bundledFfmpeg: runtimeInfo.bundledFfmpeg,
        bundledPython: runtimeInfo.bundledPython,
        releaseNotes: defaultNotes,
        releaseUrl: null,
        checkedAt,
        message: `Tidak dapat menjangkau server pembaruan (mode offline). Versi terpasang: v${currentVersion}.`,
      };
    }
  }

  return {
    currentVersion,
    latestVersion: currentVersion,
    updateAvailable: false,
    status: "up-to-date",
    runtime: runtimeInfo.mode,
    bundledFfmpeg: runtimeInfo.bundledFfmpeg,
    bundledPython: runtimeInfo.bundledPython,
    releaseNotes: defaultNotes,
    releaseUrl: null,
    checkedAt,
    message: `KlipDesk v${currentVersion} siap digunakan (mode ${runtimeInfo.mode}).`,
  };
}

async function showCheckUpdatesDialog() {
  try {
    const info = await checkForUpdates();
    const runtimeLabel = info.runtime === "standalone" ? "Standalone (Mandiri)" : "Development";
    const detailLines = [
      `Versi Terpasang : v${info.currentVersion}`,
      `Mode Runtime    : ${runtimeLabel}`,
      `FFmpeg Terbundel: ${info.bundledFfmpeg ? "Aktif" : "Sistem / Eksternal"}`,
      `Python Terbundel: ${info.bundledPython ? "Aktif" : "Venv / uv"}`,
      "",
      info.releaseNotes,
    ];
    const buttons = info.updateAvailable && info.releaseUrl ? ["Unduh Pembaruan", "Tutup"] : ["OK"];
    const parentWin = mainWindow && !mainWindow.isDestroyed() ? mainWindow : undefined;
    const res = await dialog.showMessageBox(parentWin, {
      type: "info",
      title: "Pembaruan KlipDesk",
      message: info.message,
      detail: detailLines.join("\n"),
      buttons,
      defaultId: 0,
    });
    if (info.updateAvailable && info.releaseUrl && res.response === 0) {
      void shell.openExternal(info.releaseUrl);
    }
  } catch (err) {
    logError(`Gagal menampilkan dialog pembaruan: ${err instanceof Error ? err.message : String(err)}`, "updater");
  }
}

function resolveBackendCommand(backendDir, port) {
  const bundledPython = resolveBundledPython();
  if (bundledPython) {
    return {
      cmd: bundledPython.pythonBin,
      args: ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", String(port)],
      useUv: false,
      bundledPython,
    };
  }

  const candidates = [
    path.join(backendDir, ".venv", "bin", "uvicorn"),
    process.env.KLIPDESK_BACKEND_VENV
      ? path.join(process.env.KLIPDESK_BACKEND_VENV, "bin", "uvicorn")
      : null,
    path.join(app.getPath("userData"), "backend-venv", "bin", "uvicorn"),
    path.join(ROOT_DIR, "backend", ".venv", "bin", "uvicorn"),
    app.isPackaged && process.resourcesPath
      ? path.resolve(process.resourcesPath, "..", "..", "..", "..", "..", "backend", ".venv", "bin", "uvicorn")
      : null,
  ].filter(Boolean);

  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) {
      return {
        cmd: candidate,
        args: ["app.main:app", "--host", "127.0.0.1", "--port", String(port)],
        useUv: false,
        bundledPython: null,
      };
    }
  }

  return {
    cmd: "uv",
    args: ["run", "--project", backendDir, "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", String(port)],
    useUv: true,
    bundledPython: null,
  };
}

function isSafeExternalUrl(rawUrl) {
  if (typeof rawUrl !== "string") return false;
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

function isAllowedInAppOrigin(rawUrl) {
  if (typeof rawUrl !== "string") return false;
  if (rawUrl.startsWith("file://")) return true;
  try {
    const parsed = new URL(rawUrl);
    if (DEV_URL) {
      try {
        if (parsed.origin === new URL(DEV_URL).origin) return true;
      } catch {
        // Ignore invalid DEV_URL
      }
    }
    return (
      (parsed.protocol === "http:" || parsed.protocol === "https:") &&
      (parsed.hostname === "127.0.0.1" || parsed.hostname === "localhost")
    );
  } catch {
    return false;
  }
}

function checkHealth(port) {
  return new Promise((resolve) => {
    const req = http.get(
      { host: "127.0.0.1", port, path: "/api/health", timeout: 1200 },
      (res) => {
        let body = "";
        res.on("data", (chunk) => (body += chunk));
        res.on("end", () => {
          try {
            const parsed = JSON.parse(body);
            resolve(res.statusCode === 200 && parsed.status === "ok");
          } catch {
            resolve(false);
          }
        });
      },
    );
    req.on("error", () => resolve(false));
    req.on("timeout", () => {
      req.destroy();
      resolve(false);
    });
  });
}

function checkBackendCompatibility(port) {
  return new Promise((resolve) => {
    const req = http.get(
      { host: "127.0.0.1", port, path: "/api/settings", timeout: 1200 },
      (res) => {
        res.resume();
        res.on("end", () => resolve(res.statusCode === 200));
      },
    );
    req.on("error", () => resolve(false));
    req.on("timeout", () => {
      req.destroy();
      resolve(false);
    });
  });
}

function findFreePort(preferred = 8000) {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on("error", () => {
      const srv2 = net.createServer();
      srv2.unref();
      srv2.on("error", reject);
      srv2.listen(0, "127.0.0.1", () => {
        const { port } = srv2.address();
        srv2.close(() => resolve(port));
      });
    });
    srv.listen(preferred, "127.0.0.1", () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

async function waitForHealth(port, timeoutMs = 20000, proc = null) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (proc && (proc.exitCode !== null || proc.signalCode !== null)) {
      return false;
    }
    if (await checkHealth(port)) return true;
    await new Promise((r) => setTimeout(r, 250));
  }
  return false;
}

function sendBackendStatus(payload) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send("klipdesk:backend-status", {
      port: activeApiPort,
      timestamp: new Date().toISOString(),
      ...payload,
    });
  }
}

function handleUnexpectedBackendExit(code, signal) {
  logError(
    `Backend KlipDesk berhenti mendadak (code=${code ?? "null"}, signal=${signal ?? "null"}).`,
    "watchdog",
  );

  if (backendAutoRestartAttempts < MAX_BACKEND_AUTO_RESTARTS && !isRestartingBackend) {
    backendAutoRestartAttempts += 1;
    isRestartingBackend = true;

    logWarn(
      `Menjadwalkan auto-restart backend #${backendAutoRestartAttempts}/${MAX_BACKEND_AUTO_RESTARTS} dalam ${BACKEND_RESTART_BACKOFF_MS}ms...`,
      "watchdog",
    );
    sendBackendStatus({
      status: "restarting",
      attempt: backendAutoRestartAttempts,
      maxAttempts: MAX_BACKEND_AUTO_RESTARTS,
      code,
      signal,
      message: "Backend berhenti mendadak. Memulai ulang otomatis...",
    });

    backendRestartTimer = setTimeout(async () => {
      backendRestartTimer = null;
      if (isQuitting) {
        isRestartingBackend = false;
        return;
      }

      try {
        await startOwnedBackendOnPort(activeApiPort);
        isRestartingBackend = false;
        logInfo(`Backend berhasil dimulai ulang di port ${activeApiPort}.`, "watchdog");
        sendBackendStatus({
          status: "running",
          recovered: true,
          attempt: backendAutoRestartAttempts,
          maxAttempts: MAX_BACKEND_AUTO_RESTARTS,
          message: "Backend kembali aktif.",
        });
      } catch (err) {
        isRestartingBackend = false;
        const msg = err instanceof Error ? err.message : String(err);
        logError(`Auto-restart backend gagal: ${msg}`, "watchdog");
        sendBackendStatus({
          status: "crashed",
          attempt: backendAutoRestartAttempts,
          maxAttempts: MAX_BACKEND_AUTO_RESTARTS,
          code,
          signal,
          message: `Backend gagal dimulai ulang: ${msg}`,
        });
      }
    }, BACKEND_RESTART_BACKOFF_MS);
    return;
  }

  logError(
    `Batas auto-restart backend (${MAX_BACKEND_AUTO_RESTARTS}x) sudah tercapai; tidak memulai ulang lagi.`,
    "watchdog",
  );
  sendBackendStatus({
    status: "crashed",
    attempt: backendAutoRestartAttempts,
    maxAttempts: MAX_BACKEND_AUTO_RESTARTS,
    code,
    signal,
    message: "Backend berhenti mendadak. Buka folder log untuk melihat detail error.",
  });
}

async function startOwnedBackendOnPort(port) {
  const backendDir = resolveBackendDir();
  const dataDir = resolveDataDir();
  fs.mkdirSync(dataDir, { recursive: true });

  const bundledFfmpeg = resolveBundledFfmpeg();
  const { cmd, args, useUv, bundledPython } = resolveBackendCommand(backendDir, port);

  const home = os.homedir();
  const extraPaths = [
    bundledFfmpeg ? bundledFfmpeg.binDir : null,
    bundledPython ? path.join(bundledPython.pythonHome, "bin") : null,
    path.join(home, ".local", "bin"),
    "/opt/homebrew/bin",
    "/usr/local/bin",
    process.env.PATH || "",
  ];
  const env = {
    ...process.env,
    PATH: extraPaths.filter(Boolean).join(":"),
    PYTHONUNBUFFERED: "1",
    KLIPDESK_DATA_DIR: dataDir,
  };

  if (bundledFfmpeg) {
    env.KLIPDESK_FFMPEG_BIN = bundledFfmpeg.ffmpegPath;
    if (bundledFfmpeg.ffprobePath) {
      env.KLIPDESK_FFPROBE_BIN = bundledFfmpeg.ffprobePath;
    }
    logInfo(
      `Menggunakan FFmpeg terbundel: ${bundledFfmpeg.ffmpegPath} (ffprobe=${bundledFfmpeg.ffprobePath ?? "tidak ada"})`,
      "lifecycle",
    );
  }

  if (bundledPython) {
    env.PYTHONHOME = bundledPython.pythonHome;
    env.PYTHONPATH = [backendDir, bundledPython.sitePackages, process.env.PYTHONPATH]
      .filter(Boolean)
      .join(path.delimiter);
    env.PYTHONNOUSERSITE = "1";
    env.PYTHONDONTWRITEBYTECODE = "1";
    logInfo(
      `Menggunakan Python runtime standalone: ${bundledPython.pythonBin} (PYTHONHOME=${bundledPython.pythonHome})`,
      "lifecycle",
    );
  } else if (useUv && app.isPackaged) {
    env.UV_PROJECT_ENVIRONMENT = path.join(app.getPath("userData"), "backend-venv");
  }

  logInfo(
    `Menjalankan backend: ${cmd} ${args.join(" ")} (cwd=${backendDir}, KLIPDESK_DATA_DIR=${dataDir})`,
    "lifecycle",
  );

  const proc = spawn(cmd, args, {
    cwd: backendDir,
    env,
    stdio: ["ignore", "pipe", "pipe"],
    detached: process.platform !== "win32",
  });

  backendProc = proc;
  backendOwnedByElectron = true;

  attachStreamLogger(proc.stdout, "INFO", "backend");
  attachStreamLogger(proc.stderr, "WARN", "backend");

  proc.on("error", (err) => {
    logError(`Gagal menjalankan proses backend: ${err.message}`, "backend");
  });

  proc.on("exit", (code, signal) => {
    logInfo(`Proses backend keluar (pid=${proc.pid ?? "unknown"}, code=${code ?? "null"}, signal=${signal ?? "null"}).`, "backend");
    if (backendProc === proc) {
      backendProc = null;
    }
    if (isQuitting || isStoppingBackend || !backendOwnedByElectron || !backendReadyOnce) {
      return;
    }
    handleUnexpectedBackendExit(code, signal);
  });

  const healthy = await waitForHealth(port, 20000, proc);
  if (!healthy) {
    await stopBackendIfOwned();
    throw new Error(`Backend KlipDesk tidak merespons di port ${port}. Periksa log di ${LOG_FILE}`);
  }
  return port;
}

async function ensureBackendRunning() {
  // Reuse port 8000 only when health and settings endpoints both work.
  if (await checkHealth(8000) && await checkBackendCompatibility(8000)) {
    activeApiPort = 8000;
    backendOwnedByElectron = false;
    backendReadyOnce = true;
    logInfo("Menggunakan backend KlipDesk kompatibel yang sudah berjalan di port 8000.", "lifecycle");
    return activeApiPort;
  }

  activeApiPort = await findFreePort(8000);
  await startOwnedBackendOnPort(activeApiPort);
  backendReadyOnce = true;
  return activeApiPort;
}

function isProcessGroupAlive(pid) {
  try {
    process.kill(-pid, 0);
    return true;
  } catch (err) {
    return Boolean(err && err.code === "EPERM");
  }
}

function isProcessAlive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (err) {
    return Boolean(err && err.code === "EPERM");
  }
}

function signalBackendTree(proc, pid, signal) {
  if (process.platform !== "win32" && typeof pid === "number" && pid > 0) {
    try {
      process.kill(-pid, signal);
      return;
    } catch (err) {
      if (err && err.code === "ESRCH") {
        return;
      }
    }
  }
  try {
    proc.kill(signal);
  } catch {
    // Process already exited
  }
}

async function stopBackendIfOwned(timeoutMs = BACKEND_STOP_TIMEOUT_MS) {
  if (stopBackendPromise) {
    return stopBackendPromise;
  }

  if (backendRestartTimer) {
    clearTimeout(backendRestartTimer);
    backendRestartTimer = null;
  }

  const proc = backendProc;
  if (!backendOwnedByElectron || !proc) {
    return;
  }

  const pid = proc.pid;
  const isPosix = process.platform !== "win32";
  const alreadyExited = proc.exitCode !== null || proc.signalCode !== null;
  if (alreadyExited && (!isPosix || !pid || !isProcessGroupAlive(pid))) {
    if (backendProc === proc) {
      backendProc = null;
    }
    return;
  }

  isStoppingBackend = true;
  stopBackendPromise = (async () => {
    try {
      logInfo(`Menghentikan backend (pid=${pid ?? "unknown"}) beserta process group...`, "lifecycle");
      signalBackendTree(proc, pid, "SIGTERM");

      const deadline = Date.now() + timeoutMs;
      while (Date.now() < deadline) {
        const procDone = proc.exitCode !== null || proc.signalCode !== null;
        const treeAlive = isPosix && pid ? isProcessGroupAlive(pid) : !procDone && pid ? isProcessAlive(pid) : false;
        if (procDone && !treeAlive) {
          logInfo(`Backend dan seluruh child process berhenti bersih (pid=${pid ?? "unknown"}).`, "lifecycle");
          return;
        }
        await new Promise((resolve) => setTimeout(resolve, 100));
      }

      logWarn(
        `Backend (pid=${pid ?? "unknown"}) masih aktif setelah ${timeoutMs}ms; mengirim SIGKILL ke process group.`,
        "lifecycle",
      );
      signalBackendTree(proc, pid, "SIGKILL");

      const killDeadline = Date.now() + 500;
      while (Date.now() < killDeadline) {
        const procDone = proc.exitCode !== null || proc.signalCode !== null;
        const treeAlive = isPosix && pid ? isProcessGroupAlive(pid) : !procDone && pid ? isProcessAlive(pid) : false;
        if (procDone && !treeAlive) {
          break;
        }
        await new Promise((resolve) => setTimeout(resolve, 50));
      }
    } finally {
      if (backendProc === proc) {
        backendProc = null;
      }
      isStoppingBackend = false;
      stopBackendPromise = null;
    }
  })();

  return stopBackendPromise;
}

async function openLogsFolder() {
  try {
    fs.mkdirSync(LOG_DIR, { recursive: true });
    const errMsg = await shell.openPath(LOG_DIR);
    if (errMsg) {
      logError(`Gagal membuka folder log (${LOG_DIR}): ${errMsg}`);
      return false;
    }
    return true;
  } catch (err) {
    logError(`Gagal membuka folder log (${LOG_DIR}): ${err instanceof Error ? err.message : String(err)}`);
    return false;
  }
}

function sendMenuAction(action) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send("klipdesk:menu-action", action);
  }
}

function buildMacMenu() {
  const isMac = process.platform === "darwin";
  const template = [
    ...(isMac
      ? [
          {
            label: app.name,
            submenu: [
              { role: "about", label: "Tentang KlipDesk" },
              { type: "separator" },
              {
                label: "Pengaturan AI & Whisper...",
                accelerator: "CmdOrCtrl+,",
                click: () => sendMenuAction("open-settings"),
              },
              { type: "separator" },
              { role: "services" },
              { type: "separator" },
              { role: "hide" },
              { role: "hideOthers" },
              { role: "unhide" },
              { type: "separator" },
              { role: "quit", label: "Keluar dari KlipDesk" },
            ],
          },
        ]
      : []),
    {
      label: "File",
      submenu: [
        {
          label: "Video Baru",
          accelerator: "CmdOrCtrl+N",
          click: () => sendMenuAction("new-video"),
        },
        {
          label: "Buka File Video Lokal...",
          accelerator: "CmdOrCtrl+O",
          click: () => sendMenuAction("pick-video"),
        },
        { type: "separator" },
        isMac ? { role: "close" } : { role: "quit" },
      ],
    },
    {
      label: "Edit",
      submenu: [
        { role: "undo" },
        { role: "redo" },
        { type: "separator" },
        { role: "cut" },
        { role: "copy" },
        { role: "paste" },
        { role: "selectAll" },
      ],
    },
    {
      label: "View",
      submenu: [
        { role: "reload" },
        { role: "forceReload" },
        { role: "toggleDevTools" },
        { type: "separator" },
        { role: "resetZoom" },
        { role: "zoomIn" },
        { role: "zoomOut" },
        { type: "separator" },
        { role: "togglefullscreen" },
      ],
    },
    {
      label: "Window",
      submenu: [
        { role: "minimize" },
        { role: "zoom" },
        ...(isMac ? [{ type: "separator" }, { role: "front" }] : [{ role: "close" }]),
      ],
    },
    {
      role: "help",
      label: "Help",
      submenu: [
        {
          label: "Cek Pembaruan KlipDesk...",
          click: () => {
            void showCheckUpdatesDialog();
          },
        },
        { type: "separator" },
        {
          label: "Buka Folder Log...",
          click: () => {
            void openLogsFolder();
          },
        },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function createWindow() {
  process.env.KLIPDESK_API_PORT = String(activeApiPort);
  nativeTheme.themeSource = "dark";

  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 940,
    minHeight: 620,
    title: "KlipDesk",
    backgroundColor: "#0d0f12",
    titleBarStyle: process.platform === "darwin" ? "hiddenInset" : "default",
    trafficLightPosition: process.platform === "darwin" ? { x: 16, y: 20 } : undefined,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      additionalArguments: [
        `--klipdesk-api-port=${activeApiPort}`,
        `--klipdesk-app-version=${app.getVersion()}`,
      ],
    },
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (isSafeExternalUrl(url)) {
      shell.openExternal(url).catch((err) => {
        logError(`Gagal membuka tautan eksternal (${url}): ${err instanceof Error ? err.message : String(err)}`);
      });
    } else {
      logWarn(`Memblokir window.open ke URL tidak diizinkan: ${String(url)}`, "security");
    }
    return { action: "deny" };
  });

  mainWindow.webContents.on("will-navigate", (event, url) => {
    if (isAllowedInAppOrigin(url)) return;
    event.preventDefault();
    if (isSafeExternalUrl(url)) {
      shell.openExternal(url).catch((err) => {
        logError(`Gagal membuka tautan eksternal (${url}): ${err instanceof Error ? err.message : String(err)}`);
      });
    } else {
      logWarn(`Memblokir navigasi ke URL tidak diizinkan: ${String(url)}`, "security");
    }
  });

  mainWindow.once("ready-to-show", () => {
    mainWindow?.show();
  });

  const frontendDist = resolveFrontendDist();
  if (DEV_URL) {
    mainWindow.loadURL(DEV_URL);
  } else if (fs.existsSync(frontendDist)) {
    mainWindow.loadFile(frontendDist);
  } else {
    mainWindow.loadURL("http://127.0.0.1:5173");
  }

  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

// Native macOS IPC Bridges
ipcMain.handle("klipdesk:pick-video-file", async () => {
  if (!mainWindow) return null;
  const res = await dialog.showOpenDialog(mainWindow, {
    title: "Pilih File Video untuk KlipDesk",
    properties: ["openFile"],
    filters: [
      {
        name: "Video",
        extensions: ["mp4", "mov", "mkv", "webm", "m4v", "avi"],
      },
    ],
  });
  if (res.canceled || res.filePaths.length === 0) return null;
  const filePath = res.filePaths[0];
  const stat = fs.statSync(filePath);
  return {
    path: filePath,
    name: path.basename(filePath),
    size: stat.size,
  };
});

ipcMain.handle("klipdesk:pick-audio-file", async () => {
  if (!mainWindow) return null;
  const res = await dialog.showOpenDialog(mainWindow, {
    title: "Pilih File Audio BGM untuk KlipDesk",
    properties: ["openFile"],
    filters: [
      {
        name: "Audio",
        extensions: ["mp3", "wav", "m4a", "aac", "flac", "ogg"],
      },
    ],
  });
  if (res.canceled || res.filePaths.length === 0) return null;
  const filePath = res.filePaths[0];
  const stat = fs.statSync(filePath);
  return {
    path: filePath,
    name: path.basename(filePath),
    size: stat.size,
  };
});

ipcMain.handle("klipdesk:encrypt-secret", async (_event, plaintext) => {
  if (typeof plaintext !== "string") return null;
  if (plaintext.length === 0) return "";

  try {
    if (safeStorage && typeof safeStorage.isEncryptionAvailable === "function" && safeStorage.isEncryptionAvailable()) {
      const encrypted = safeStorage.encryptString(plaintext);
      return `${SAFE_STORAGE_PREFIX}${encrypted.toString("base64")}`;
    }
  } catch (err) {
    logWarn(
      `Enkripsi Keychain safeStorage gagal, beralih ke fallback lokal: ${err instanceof Error ? err.message : String(err)}`,
      "security",
    );
  }

  if (!warnedSafeStorageUnavailable) {
    warnedSafeStorageUnavailable = true;
    logWarn("safeStorage.isEncryptionAvailable() bernilai false; menggunakan fallback encoding base64.", "security");
  }
  return `${FALLBACK_STORAGE_PREFIX}${Buffer.from(plaintext, "utf8").toString("base64")}`;
});

ipcMain.handle("klipdesk:decrypt-secret", async (_event, payload) => {
  if (typeof payload !== "string") return null;
  if (payload.length === 0) return "";

  if (payload.startsWith(SAFE_STORAGE_PREFIX)) {
    const encoded = payload.slice(SAFE_STORAGE_PREFIX.length);
    try {
      if (!safeStorage || typeof safeStorage.isEncryptionAvailable !== "function" || !safeStorage.isEncryptionAvailable()) {
        logWarn("Tidak dapat mendekripsi secret Keychain karena safeStorage tidak tersedia.", "security");
        return null;
      }
      return safeStorage.decryptString(Buffer.from(encoded, "base64"));
    } catch (err) {
      logWarn(
        `Dekripsi Keychain safeStorage gagal: ${err instanceof Error ? err.message : String(err)}`,
        "security",
      );
      return null;
    }
  }

  if (payload.startsWith(FALLBACK_STORAGE_PREFIX)) {
    const encoded = payload.slice(FALLBACK_STORAGE_PREFIX.length);
    try {
      return Buffer.from(encoded, "base64").toString("utf8");
    } catch {
      return null;
    }
  }

  // Graceful compatibility for raw base64 safeStorage payloads or legacy plaintext
  try {
    if (safeStorage && typeof safeStorage.isEncryptionAvailable === "function" && safeStorage.isEncryptionAvailable()) {
      return safeStorage.decryptString(Buffer.from(payload, "base64"));
    }
  } catch {
    // Fall through to legacy plaintext return
  }
  return payload;
});
const YOUTUBE_KEY_FILE = () => path.join(app.getPath("userData"), "youtube-data-api-key.enc");
ipcMain.handle("klipdesk:set-youtube-api-key", async (_event, plaintext) => {
  if (typeof plaintext !== "string" || !plaintext.trim()) throw new Error("YouTube API key kosong");
  if (!safeStorage.isEncryptionAvailable()) throw new Error("safeStorage tidak tersedia");
  const blob = `${SAFE_STORAGE_PREFIX}${safeStorage.encryptString(plaintext.trim()).toString("base64")}`;
  const file = YOUTUBE_KEY_FILE(); fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, blob, { encoding: "utf8", mode: 0o600 }); return { configured: true };
});
ipcMain.handle("klipdesk:clear-youtube-api-key", async () => { fs.rmSync(YOUTUBE_KEY_FILE(), { force: true }); return { configured: false }; });
ipcMain.handle("klipdesk:test-youtube-api-key", async () => {
  const file = YOUTUBE_KEY_FILE(); if (!fs.existsSync(file)) throw new Error("YouTube API key belum dikonfigurasi");
  let key; try { const blob=fs.readFileSync(file,"utf8"); if(!blob.startsWith(SAFE_STORAGE_PREFIX)||!safeStorage.isEncryptionAvailable()) throw new Error(); key=safeStorage.decryptString(Buffer.from(blob.slice(SAFE_STORAGE_PREFIX.length),"base64")); } catch { throw new Error("YouTube API key invalid or unavailable"); }
  const u=new URL("https://www.googleapis.com/youtube/v3/videos"); u.search=new URLSearchParams({part:"id",id:"dQw4w9WgXcQ",key}).toString(); const res=await fetch(u); if(!res.ok) throw new Error(res.status===403?"YouTube API key rejected or quota exceeded":`YouTube test failed (${res.status})`); return {configured:true};
});

ipcMain.handle("klipdesk:refresh-viral-radar", async (_event, radar) => {
  if (!radar || typeof radar !== "object") throw new Error("Invalid radar request");
  const file = YOUTUBE_KEY_FILE();
  if (!fs.existsSync(file)) throw new Error("YouTube API key belum dikonfigurasi");
  let key;
  try {
    const blob = fs.readFileSync(file, "utf8");
    if (!blob.startsWith(SAFE_STORAGE_PREFIX) || !safeStorage.isEncryptionAvailable()) throw new Error("Secure storage unavailable");
    key = safeStorage.decryptString(Buffer.from(blob.slice(SAFE_STORAGE_PREFIX.length), "base64"));
  } catch { throw new Error("YouTube API key invalid or unavailable"); }
  const keywords = Array.isArray(radar.keywords) ? radar.keywords.slice(0, 10) : ["podcast"];
  const out = [];
  try {
    for (const q of keywords) {
      const u = new URL("https://www.googleapis.com/youtube/v3/search");
      const age = radar.published_within && radar.published_within !== "all" ? ({"1h":"PT1H","6h":"PT6H","24h":"P1D","7d":"P7D","30d":"P30D"}[radar.published_within] || "P7D") : "";
      u.search = new URLSearchParams({ part: "snippet", type: "video", q: String(q), maxResults: String(Math.min(Number(radar.max_results)||50,50)), regionCode: radar.region_code || "ID", relevanceLanguage: radar.language_code || "id", ...(age ? { publishedAfter: new Date(Date.now() - ({"1h":3600000,"6h":21600000,"24h":86400000,"7d":604800000,"30d":2592000000}[radar.published_within] || 604800000)).toISOString() } : {}), ...(radar.category_id ? { videoCategoryId: String(radar.category_id) } : {}), key }).toString();
      const res = await fetch(u); if (!res.ok) throw new Error(res.status === 403 ? "YouTube quota or API key rejected" : `YouTube request failed (${res.status})`);
      const data = await res.json(); for (const item of data.items || []) { const id = item.id?.videoId; if (id) out.push({ video_id: id, title: item.snippet?.title || "", channel_title: item.snippet?.channelTitle || "", thumbnail_url: item.snippet?.thumbnails?.high?.url || item.snippet?.thumbnails?.medium?.url || item.snippet?.thumbnails?.default?.url || "", published_at: item.snippet?.publishedAt || "", youtube_url: `https://www.youtube.com/watch?v=${id}` }); }
    }
    const ids=[...new Set(out.map(v=>v.video_id))].slice(0,50); if(ids.length){const d=new URL("https://www.googleapis.com/youtube/v3/videos");d.search=new URLSearchParams({part:"snippet,statistics,contentDetails",id:ids.join(","),key}).toString();const dr=await fetch(d);if(!dr.ok)throw new Error(dr.status===403?"YouTube quota or API key rejected":`YouTube details failed (${dr.status})`);const details=await dr.json();const map=new Map((details.items||[]).map(v=>[v.id,v]));for(const v of out){const x=map.get(v.video_id);if(x){v.view_count=Number(x.statistics?.viewCount||0);v.like_count=Number(x.statistics?.likeCount||0);v.comment_count=Number(x.statistics?.commentCount||0);v.duration=x.contentDetails?.duration||"";}}}
  } catch (err) { throw new Error(err instanceof Error ? err.message : "YouTube network error"); }
  return out.slice(0, 50);
});
ipcMain.handle("klipdesk:reveal-in-finder", async (_event, filePath) => {
  if (!filePath || typeof filePath !== "string") return false;
  if (!fs.existsSync(filePath)) return false;
  shell.showItemInFolder(filePath);
  return true;
});

ipcMain.handle("klipdesk:open-external", async (_event, url) => {
  if (isSafeExternalUrl(url)) {
    await shell.openExternal(url);
    return true;
  }
  return false;
});

ipcMain.handle("klipdesk:open-logs-folder", async () => openLogsFolder());

ipcMain.handle("klipdesk:pick-folder", async () => {
  if (!mainWindow) return null;
  const res = await dialog.showOpenDialog(mainWindow, {
    title: "Pilih Folder Watch KlipDesk",
    properties: ["openDirectory", "createDirectory"],
  });
  if (res.canceled || res.filePaths.length === 0) return null;
  return res.filePaths[0];
});

ipcMain.handle("klipdesk:check-updates", async () => checkForUpdates());

ipcMain.handle("klipdesk:get-runtime-info", async () => getRuntimeInfo());

process.on("uncaughtException", (err) => {
  logError(`Uncaught exception: ${err.stack || err.message}`, "electron");
});

process.on("unhandledRejection", (reason) => {
  logError(`Unhandled rejection: ${reason instanceof Error ? reason.stack || reason.message : String(reason)}`, "electron");
});

for (const sig of ["SIGINT", "SIGTERM"]) {
  process.on(sig, () => {
    if (isQuitting) return;
    logInfo(`Menerima sinyal ${sig}, menutup KlipDesk...`, "lifecycle");
    app.quit();
  });
}

app.whenReady().then(async () => {
  initLogger();
  logInfo(
    `KlipDesk dimulai (packaged=${app.isPackaged}, platform=${process.platform}, dataDir=${resolveDataDir()}, logFile=${LOG_FILE})`,
    "lifecycle",
  );

  try {
    await ensureBackendRunning();
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    logError(`Backend gagal berjalan saat startup: ${msg}`, "lifecycle");
    dialog.showErrorBox("KlipDesk Backend Gagal Berjalan", msg);
    app.quit();
    return;
  }

  buildMacMenu();
  createWindow();

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow();
    }
  });
});

app.on("before-quit", (event) => {
  if (quitCompleted) return;
  if (isQuitting) {
    event.preventDefault();
    return;
  }

  isQuitting = true;
  if (backendRestartTimer) {
    clearTimeout(backendRestartTimer);
    backendRestartTimer = null;
  }

  const hasOwnedRunningBackend =
    backendOwnedByElectron &&
    backendProc &&
    (backendProc.exitCode === null ||
      (process.platform !== "win32" && backendProc.pid && isProcessGroupAlive(backendProc.pid)));

  if (hasOwnedRunningBackend || stopBackendPromise) {
    event.preventDefault();
    stopBackendIfOwned()
      .catch((err) => {
        logError(
          `Gagal menghentikan backend saat keluar: ${err instanceof Error ? err.message : String(err)}`,
          "lifecycle",
        );
      })
      .finally(() => {
        quitCompleted = true;
        app.quit();
      });
  } else {
    quitCompleted = true;
  }
});

app.on("will-quit", () => {
  closeLogger();
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});
