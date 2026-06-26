const { app, BrowserWindow, dialog, ipcMain } = require("electron");
const { spawn } = require("node:child_process");
const path = require("node:path");
const fs = require("node:fs");

const API_PORT = 8765;
let backendProcess = null;
let cleanupStarted = false;

function createWindow() {
  const win = new BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 1180,
    minHeight: 760,
    backgroundColor: "#0f172a",
    title: "Bing Rewards 运营台",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false
    }
  });

  win.loadFile(path.join(__dirname, "..", "desktop", "index.html"));
}

function startBackend() {
  const backendDir = path.join(__dirname, "..", "backend");
  const python = process.env.PYTHON || "python";
  backendProcess = spawn(
    python,
    ["-m", "uvicorn", "app.run:app", "--host", "127.0.0.1", "--port", String(API_PORT)],
    {
      cwd: backendDir,
      env: { ...process.env, PYTHONUNBUFFERED: "1" },
      windowsHide: true
    }
  );

  backendProcess.stdout.on("data", (data) => {
    console.log(`[backend] ${data.toString().trim()}`);
  });
  backendProcess.stderr.on("data", (data) => {
    console.error(`[backend] ${data.toString().trim()}`);
  });
  backendProcess.on("exit", (code) => {
    if (code !== null && code !== 0) {
      console.error(`Backend exited with code ${code}`);
    }
    backendProcess = null;
  });
}

ipcMain.handle("dialog:openImport", async () => {
  const result = await dialog.showOpenDialog({
    title: "导入账号",
    properties: ["openFile"],
    filters: [
      { name: "Account files", extensions: ["txt", "csv", "xlsx", "xlsm", "json"] }
    ]
  });
  if (result.canceled || !result.filePaths.length) {
    return null;
  }
  const filePath = result.filePaths[0];
  return {
    name: path.basename(filePath),
    bytes: fs.readFileSync(filePath).toString("base64")
  };
});

app.whenReady().then(() => {
  startBackend();
  createWindow();
});

async function cleanupBackend() {
  try {
    await fetch(`http://127.0.0.1:${API_PORT}/api/runtime/cleanup`, { method: "POST" });
  } catch (error) {
    console.error(`Backend cleanup failed: ${error.message || error}`);
  }
}

function killBackend() {
  if (backendProcess) {
    backendProcess.kill();
    backendProcess = null;
  }
}

app.on("before-quit", (event) => {
  if (cleanupStarted) return;
  cleanupStarted = true;
  event.preventDefault();
  cleanupBackend().finally(() => {
    killBackend();
    app.quit();
  });
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});

app.on("activate", () => {
  if (BrowserWindow.getAllWindows().length === 0) {
    createWindow();
  }
});
