const { app, BrowserWindow, dialog, shell, Menu } = require("electron");
const { spawn } = require("node:child_process");
const { join } = require("node:path");
const { createInterface } = require("node:readline");
app.setName("Lintel");
const smoke = process.argv.includes("--smoke-test");
let child,
  window,
  closing = false;
function fail(error) {
  if (closing) return;
  closing = true;
  console.error(error);
  if (!smoke) dialog.showErrorBox("Lintel could not start", String(error));
  child?.stdin?.end();
  app.exit(1);
}
function launch() {
  const python = app.isPackaged
    ? join(process.resourcesPath, "python/bin/python3.12")
    : join(__dirname, "../../../.venv/bin/python");
  const env = {
    ...process.env,
    PYTHONDONTWRITEBYTECODE: "1",
    PYTHONNOUSERSITE: "1",
  };
  delete env.PYTHONPATH;
  delete env.PYTHONHOME;
  child = spawn(python, ["-P", "-m", "lintel_harness.watch.desktop"], {
    env,
    cwd: app.getPath("home"),
    stdio: ["pipe", "pipe", "inherit"],
  });
  const timer = setTimeout(
    () => fail("Python did not start within 45 seconds"),
    45000,
  );
  child.on("error", fail);
  child.on("exit", (code) => {
    if (closing) app.exit(code ?? 1);
    else fail("Python server exited (" + code + ")");
  });
  createInterface({ input: child.stdout }).once("line", (url) => {
    clearTimeout(timer);
    if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(url))
      return fail("Invalid Python startup response");
    openWindow(url).catch(fail);
  });
}
async function openWindow(origin, route = "/workspace") {
  const current = new BrowserWindow({
    width: 1340,
    height: 900,
    minWidth: 660,
    minHeight: 510,
    show: !smoke,
    backgroundColor: "#101114",
    ...(process.platform === "darwin"
      ? { titleBarStyle: "hidden", trafficLightPosition: { x: 16, y: 17 } }
      : {}),
    webPreferences: {
      preload: join(__dirname, "preload.cjs"),
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  if (route === "/workspace") window = current;
  const web = current.webContents;
  web.session.setPermissionRequestHandler((sender, permission, reply, details) =>
    reply(BrowserWindow.fromWebContents(sender) !== null && permission === "notifications" && details.isMainFrame &&
      details.requestingUrl.startsWith(origin + "/")),
  );
  web.on("will-navigate", (event, url) => {
    if (new URL(url).origin !== origin) event.preventDefault();
  });
  web.setWindowOpenHandler(({ url }) => {
    const dest = new URL(url);
    if (dest.origin === origin && ["/workspace", "/logs"].includes(dest.pathname)
      && /^[a-f0-9]{32}$/.test(dest.searchParams.get("session") || "")
      && /^[a-f0-9-]{36}$/.test(dest.searchParams.get("reopen") || "")) {
      const query = new URLSearchParams({session:dest.searchParams.get("session"),reopen:dest.searchParams.get("reopen")});
      void openWindow(origin, dest.pathname + "?" + query).catch(fail);
      return { action: "deny" };
    }
    if (
      dest.origin === origin ||
      (["http:", "https:"].includes(dest.protocol) &&
        ["localhost", "127.0.0.1", "[::1]"].includes(dest.hostname))
    )
      void shell.openExternal(url);
    return { action: "deny" };
  });
  await current.loadURL(origin + route);
  if (smoke && route === "/workspace") {
    if (
      !(await web.executeJavaScript(
        "!!document.querySelector('#composer') && !document.documentElement.dataset.error",
      ))
    )
      throw Error("Workspace did not mount");
    await web.executeJavaScript(`(async()=>{
    const response=await fetch('/api/workspace')
    if(!response.ok || !Array.isArray((await response.json()).sessions))throw Error('Missing Python workspace')
    document.querySelector('#open-settings').click()
    if(!document.querySelector('#settings').open)throw Error('Settings failed to open')
    document.querySelector('#settings-close').click()
   })()`);
    if (process.platform === "darwin") {
      window.setSize(660, 610);
      await web.executeJavaScript(`(async()=>{
       await new Promise(resolve=>setTimeout(resolve,250))
       const header=document.querySelector('#app-header')
       const logo=header.querySelector('.app-logo').getBoundingClientRect()
       if(innerWidth!==660 || logo.left<90 || header.scrollWidth>innerWidth ||
         getComputedStyle(header).getPropertyValue('-webkit-app-region')!=='drag')
         throw Error('Invalid macOS title bar geometry '+JSON.stringify([innerWidth,logo.left,header.scrollWidth]))
     })()`);
    }
    const opened = new Promise((resolve,reject)=>{
      const timeout=setTimeout(()=>reject(Error("Secondary workspace did not load")),8000);
      app.once("browser-window-created",(_event,other)=>{
        other.webContents.once("did-finish-load",()=>{
          clearTimeout(timeout);
          resolve(other);
        });
      });
    });
    await web.executeJavaScript(`window.open('/workspace?session=${"0".repeat(32)}&reopen=${"1".repeat(36)}','_blank','noopener');void 0`);
    const secondary=await opened;
    if (secondary===current || !secondary.webContents.getURL().startsWith(origin+"/workspace?session="))
      throw Error("Secondary workspace was not isolated");
    secondary.close();
    console.log("Lintel workspace ready; secondary window opened");
    app.quit();
  }
}
app.on("before-quit", (event) => {
  if (!child || closing) return;
  event.preventDefault();
  closing = true;
  child.stdin.end();
  setTimeout(() => child.kill(), 8000).unref();
});
app.on("window-all-closed", () => app.quit());
if (smoke) {
  const profile = require("node:fs").mkdtempSync(
    join(app.getPath("temp"), "harness-smoke-"),
  );
  app.setPath("userData", profile);
}
if (!app.requestSingleInstanceLock()) app.exit(1);
else {
  app.on("second-instance", () => window?.focus());
  app
    .whenReady()
    .then(() => {
      if (process.platform === "darwin") {
        app.dock.setIcon(join(__dirname, "../assets/Lintel.png"));
        Menu.setApplicationMenu(
          Menu.buildFromTemplate([
            {
              label: "Lintel",
              submenu: [
                { role: "about" },
                { type: "separator" },
                {
                  label: "Settings…",
                  accelerator: "Cmd+,",
                  click: () =>
                    window?.webContents.executeJavaScript(
                      "document.getElementById('open-settings')?.click()",
                    ),
                },
                { type: "separator" },
                { role: "hide" },
                { role: "hideOthers" },
                { role: "unhide" },
                { type: "separator" },
                { role: "quit" },
              ],
            },
            { role: "fileMenu" },
            { role: "editMenu" },
            { role: "viewMenu" },
            { role: "windowMenu" },
          ]),
        );
      }
      launch();
    })
    .catch(fail);
}
