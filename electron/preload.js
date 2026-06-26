const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("desktopBridge", {
  openImportFile: () => ipcRenderer.invoke("dialog:openImport")
});
