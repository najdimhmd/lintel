import "./ui.js";
import { startWorkspace } from "./controller.js";
import { startRoom } from "./room.js";
export { Workspace } from "./Workspace";
export { Builds } from "./Builds";
export { Settings } from "./Settings.jsx";
export { Navigation } from "./Navigation";
export function start(workspace: boolean) {
  if (workspace) startWorkspace();
  else startRoom();
}
