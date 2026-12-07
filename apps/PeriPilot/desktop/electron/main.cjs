const { app, BrowserWindow, ipcMain, shell } = require('electron');
const path = require('path');
const { spawn } = require('child_process');
const http = require('http');

const BRIDGE_PORT = Number(process.env.PERIPILOT_BRIDGE_PORT || 8765);
const BRIDGE_URL = `http://127.0.0.1:${BRIDGE_PORT}`;
const WSL_DISTRO = process.env.PERIPILOT_WSL_DISTRO || 'Ubuntu';

function toWslPath(winPath) {
  const m = /^([A-Za-z]):[\\/](.*)$/.exec(winPath);
  if (!m) return winPath.replace(/\\/g, '/');
  return `/mnt/${m[1].toLowerCase()}/${m[2].replace(/\\/g, '/')}`;
}

const DEFAULT_BACKEND_DIR = path.resolve(__dirname, '..', '..', 'backend');
const WSL_AGENT_DIR = process.env.PERIPILOT_WSL_AGENT_DIR || toWslPath(DEFAULT_BACKEND_DIR);

let mainWindow = null;
let bridgeProc = null;

function probeHealth() {
  return new Promise((resolve) => {
    const req = http.get(`${BRIDGE_URL}/api/health`, { timeout: 1500 }, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on('error', () => resolve(false));
    req.on('timeout', () => {
      req.destroy();
      resolve(false);
    });
  });
}

async function ensureBridge() {
  if (await probeHealth()) {
    return { started: false, alreadyRunning: true, url: BRIDGE_URL };
  }
  if (process.env.PERIPILOT_NO_AUTO_BRIDGE === '1') {
    return { started: false, alreadyRunning: false, url: BRIDGE_URL };
  }

  if (process.platform === 'win32') {
    const py = process.env.PERIPILOT_WSL_PYTHON || `${WSL_AGENT_DIR}/.venv/bin/python`;
    bridgeProc = spawn(
      'wsl.exe',
      ['-d', WSL_DISTRO, '--', py, '-m', 'peripilot.bridge', '--host', '127.0.0.1', '--port', String(BRIDGE_PORT)],
      { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] }
    );
  } else {
    const py = process.env.PERIPILOT_PYTHON || path.join(DEFAULT_BACKEND_DIR, '.venv', 'bin', 'python');
    bridgeProc = spawn(
      py,
      ['-m', 'peripilot.bridge', '--host', '127.0.0.1', '--port', String(BRIDGE_PORT)],
      { cwd: DEFAULT_BACKEND_DIR, stdio: ['ignore', 'pipe', 'pipe'] }
    );
  }

  bridgeProc.stdout.on('data', (chunk) => {
    process.stdout.write(`[peripilot-bridge] ${chunk}`);
  });
  bridgeProc.stderr.on('data', (chunk) => {
    process.stderr.write(`[peripilot-bridge] ${chunk}`);
  });
  bridgeProc.on('exit', (code) => {
    console.log(`[peripilot-bridge] exited with code ${code}`);
    bridgeProc = null;
  });

  // Poll up to 15s for bridge startup
  for (let i = 0; i < 30; i += 1) {
    if (await probeHealth()) {
      return { started: true, alreadyRunning: false, url: BRIDGE_URL };
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  return { started: true, alreadyRunning: false, url: BRIDGE_URL, timedOut: true };
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1540,
    height: 940,
    minWidth: 1180,
    minHeight: 720,
    backgroundColor: '#0b101b',
    title: 'PeriPilot — Peridigm Deterministic Simulation Agent',
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  const devUrl = process.env.ELECTRON_DEV_URL;
  if (devUrl) {
    mainWindow.loadURL(devUrl);
  } else {
    mainWindow.loadFile(path.join(__dirname, '..', 'dist', 'index.html'));
  }

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: 'deny' };
  });

  mainWindow.on('closed', () => {
    mainWindow = null;
  });
}

ipcMain.handle('peripilot:getBridgeUrl', () => BRIDGE_URL);
ipcMain.handle('peripilot:restartBridge', async () => {
  if (bridgeProc) {
    try { bridgeProc.kill(); } catch {}
    bridgeProc = null;
  }
  return ensureBridge();
});

app.whenReady().then(async () => {
  await ensureBridge();
  createWindow();

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow();
    }
  });
});

app.on('window-all-closed', () => {
  if (bridgeProc) {
    try { bridgeProc.kill(); } catch {}
    bridgeProc = null;
  }
  if (process.platform !== 'darwin') {
    app.quit();
  }
});
