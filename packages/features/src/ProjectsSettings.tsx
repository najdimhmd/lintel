import { useEffect, useState } from "react";
import { Button } from "@overbuilt/ui";
import { Icon } from "@overbuilt/icons";
import {
  addWorkspace,
  removeWorkspace,
  startConversationIn,
  useKnownWorkspaces,
  customize,
  identity,
  relink,
  useFolderInfo,
} from "./workspaces";

function count(n: number, word: string) {
  return n + " " + word + (n === 1 ? "" : "s");
}

export function ProjectsSettings() {
  useEffect(() => {
    const reveal = () => document.querySelector('#settings .links [aria-current="page"]')
      ?.scrollIntoView({block:"nearest",inline:"center"});
    reveal();
    window.addEventListener("resize",reveal);
    return () => window.removeEventListener("resize",reveal);
  }, []);
  const known = useKnownWorkspaces();
  const { pins, labels } = identity.useValue();
  const info = useFolderInfo(known.map((w) => w.path));
  const [editing, setEditing] = useState("");
  const [destination, setDestination] = useState("");
  const [error, setError] = useState("");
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
            const pinned = pins.includes(w.path);
            const label = labels[w.path] ?? {};
            const mark =
              label.mark || w.name.split("/").pop()!.slice(0, 2).toUpperCase();
            const color = label.color ?? "#5582cf";
            const change = (value: typeof label) =>
              customize({
                labels: { ...labels, [w.path]: { ...label, ...value } },
              });
            const used = [
              w.conversations && count(w.conversations, "conversation"),
              w.builds && count(w.builds, "build"),
            ].filter(Boolean);
            return (
              <div className="setting-row project-row" key={w.path}>
                <b className="project-mark" style={{ color }}>
                  {mark}
                </b>
                <div className="project-text">
                  <div className="row-title">
                    {w.name}
                    {info[w.path]?.worktree ? " · Worktree" : ""}
                  </div>
                  <small title={w.path}>
                    {w.path}
                    {used.length ? " · " + used.join(" · ") : ""}
                  </small>
                </div>
                <div className="control">
                  <Button
                    aria-label={`${pinned ? "Unpin" : "Pin"} ${w.name}`}
                    onClick={() =>
                      customize({
                        pins: pinned
                          ? pins.filter((p) => p !== w.path)
                          : [...pins, w.path],
                      })
                    }
                  >
                    {pinned ? "Unpin" : "Pin"}
                  </Button>
                  <Button
                    aria-expanded={editing === w.path}
                    onClick={() => {
                      setEditing(editing === w.path ? "" : w.path);
                      setDestination("");
                      setError("");
                    }}
                  >
                    {info[w.path]?.exists === false ? "Relink" : "Identity"}
                  </Button>
                  <Button
                    onClick={() => {
                      (
                        document.getElementById(
                          "settings",
                        ) as HTMLDialogElement | null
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
                {editing === w.path && (
                  <div className="project-identity">
                    <label>
                      Monogram
                      <input
                        maxLength={3}
                        value={label.mark ?? ""}
                        onChange={(e) => change({ mark: e.target.value })}
                      />
                    </label>
                    <label>
                      Color
                      <input
                        type="color"
                        value={color}
                        onChange={(e) => change({ color: e.target.value })}
                      />
                    </label>
                    <b
                      aria-label="Light preview"
                      style={{ background: "#fafafa", color }}
                    >
                      {mark}
                    </b>
                    <b
                      aria-label="Dark preview"
                      style={{ background: "#16171b", color }}
                    >
                      {mark}
                    </b>
                    {info[w.path]?.exists === false && (
                      <>
                        <label>
                          New folder
                          <input
                            placeholder="/path/to/project"
                            value={destination}
                            onChange={(e) => setDestination(e.target.value)}
                          />
                        </label>
                        <Button
                          onClick={() =>
                            void relink(w.path, destination)
                              .then(() => setEditing(""))
                              .catch((e) => setError(e.message))
                          }
                        >
                          Relink project
                        </Button>
                        <small>
                          Moves the shortcut and identity. Existing
                          conversations keep their original folder.
                        </small>
                        {error && <span role="alert">{error}</span>}
                      </>
                    )}
                  </div>
                )}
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
