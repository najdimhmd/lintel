// Build into the watch server's static directory to exercise its real origin and CSP.
import { spawn } from "node:child_process";
const children = [
  spawn("pnpm", ["--filter", "@harness/web", "watch"], { stdio: "inherit" }),
  spawn(".venv/bin/lintel", ["watch", "--open"], {
    stdio: "inherit",
    env: { ...process.env, LINTEL_LIVE_RELOAD: "1" },
  }),
];
function stop() {
  for (const child of children) if (child.exitCode === null) child.kill();
}
for (const child of children) {
  child.on("error", (error) => {
    console.error(error);
    process.exitCode = 1;
    stop();
  });
  child.on("exit", (code) => {
    if (code) process.exitCode = code;
    stop();
  });
}
process.on("SIGINT", stop);
process.on("SIGTERM", stop);
