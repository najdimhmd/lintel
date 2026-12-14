import { useState } from "react";
import { Button } from "@overbuilt/ui";
import { Icon } from "@overbuilt/icons";
import {
  addWorkspace,
  removeWorkspace,
  startConversationIn,
  useKnownWorkspaces,
} from "./workspaces";

function count(n: number, word: string) {
  return n + " " + word + (n === 1 ? "" : "s");
}

export function ProjectsSettings() {
  const known = useKnownWorkspaces();
  const [path, setPath] = useState("");
  return (
    <>
      <h2>Add a project</h2>
      <form
        className="group project-add"
        onSubmit={(e) => {
          e.preventDefault();
          addWorkspace(path);
          setPath("");
        }}
      >
        <input
          value={path}
          onChange={(e) => setPath(e.currentTarget.value)}
          placeholder="/path/to/your/project"
          aria-label="Project folder"
          autoComplete="off"
          required
        />
        <Button type="submit">
          <Icon name="plus" />
          Add project
        </Button>
      </form>
      <h2>Your projects</h2>
      <div className="group project-list">
        {known.length ? (
          known.map((w) => {
            const used = [
              w.conversations && count(w.conversations, "conversation"),
              w.builds && count(w.builds, "build"),
            ].filter(Boolean);
            return (
              <div className="setting-row project-row" key={w.path}>
                <b className="project-mark">{w.name.slice(0, 2).toUpperCase()}</b>
                <div className="project-text">
                  <div className="row-title">{w.name}</div>
                  <small title={w.path}>
                    {w.path}
                    {used.length ? " · " + used.join(" · ") : ""}
                  </small>
                </div>
                <div className="control">
                  <Button
                    onClick={() => {
                      (
                        document.getElementById("settings") as HTMLDialogElement | null
                      )?.close();
                      startConversationIn(w.path);
                    }}
                  >
                    New conversation
                  </Button>
                  {w.added && (
                    <Button
                      title={"Remove " + w.name}
                      aria-label={"Remove " + w.name}
                      onClick={() => removeWorkspace(w.path)}
                    >
                      <Icon name="no" />
                    </Button>
                  )}
                </div>
              </div>
            );
          })
        ) : (
          <p className="project-empty">
            No projects yet. Add a folder above, or start a conversation in one.
          </p>
        )}
      </div>
      <p className="project-note">
        Folders with conversations or builds are listed automatically. Added
        folders are saved in this browser.
      </p>
    </>
  );
}
