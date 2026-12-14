import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import {
  Navigation,
  Workspace,
  Builds,
  Settings,
  start,
} from "@overbuilt/features";

declare global {
  interface Window {
    harnessDesktop?: { platform: string };
  }
}
if (window.harnessDesktop?.platform === "darwin")
  document.documentElement.dataset.desktop = "mac";
const workspace = ["/workspace", "/logs"].includes(location.pathname);
const root = createRoot(document.getElementById("root")!);
flushSync(() =>
  root.render(
    <>
      <Navigation workspace={workspace} />
      {workspace ? <Workspace /> : <Builds />}
      <Settings />
    </>,
  ),
);
start(workspace);
