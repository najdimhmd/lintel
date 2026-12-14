const { contextBridge } = require("electron");
contextBridge.exposeInMainWorld("harnessDesktop", {
  platform: process.platform,
});
