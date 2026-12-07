const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('peripilotElectron', {
  getBridgeUrl: () => ipcRenderer.invoke('peripilot:getBridgeUrl'),
  restartBridge: () => ipcRenderer.invoke('peripilot:restartBridge'),
  platform: process.platform,
});
