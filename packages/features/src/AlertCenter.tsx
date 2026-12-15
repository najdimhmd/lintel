import { useEffect, useState } from "react";
import { Dialog } from "@overbuilt/ui";
import { acknowledge, chime, inbox, inboxKey, quietKey } from "./notifications";
import { recent } from "./Conversation";
function saved(key: string) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function QuietHours({ path }: { path: string }) {
  const [hours, setHours] = useState(() =>
    (saved(quietKey(path)) || ",").split(","),
  );
  function change(next: string[]) {
    setHours(next);
    localStorage.setItem(quietKey(path), next.join(","));
  }
  return (
    <>
      <h3 title={path}>Quiet hours · {path.split("/").filter(Boolean).pop() || path}</h3>
      <div className="runtime-actions quiet-times">
        {["From", "Until"].map((label, i) => (
          <label key={label}>
            {label}{" "}
            <input
              type="time"
              value={hours[i]}
              onChange={(e) =>
                change(hours.map((v, j) => (i === j ? e.target.value : v)))
              }
            />
          </label>
        ))}
        <button onClick={() => change(["", ""])}>Clear</button>
      </div>
    </>
  );
}
export function AlertCenter() {
  const { sessions, sid } = recent.useValue();
  const path = sessions.find((s) => s.id === sid)?.workspace;
  const [rows, setRows] = useState(inbox);
  const [status, setStatus] = useState("");
  const [failure, setFailure] = useState("");
  useEffect(() => {
    const sync = () => setRows(inbox());
    const announce = (e: Event) => setFailure((e as CustomEvent).detail);
    const storage = (e: StorageEvent) => {
      if (e.key === inboxKey) sync();
      if (e.key === "lintel.last-failure" && e.newValue)
        setFailure(JSON.parse(e.newValue).label);
    };
    window.addEventListener("lintel-inbox", sync);
    window.addEventListener("lintel-failure", announce);
    window.addEventListener("storage", storage);
    return () => {
      window.removeEventListener("lintel-inbox", sync);
      window.removeEventListener("lintel-failure", announce);
      window.removeEventListener("storage", storage);
    };
  }, []);
  return (
    <>
      <div className="sr-only" role="alert" id="background-failure">
        {failure}
      </div>
      <Dialog id="alert-center" aria-label="Notification center">
        <div className="panel-heading">
          <h2>Notification center</h2>
          <button data-close="">Close</button>
        </div>
        <div className="alert-inbox">
          {rows.length
            ? rows.map((row) => (
                <div key={row.key}>
                  <a href={row.url}>{row.label}</a>
                  <button onClick={() => acknowledge(row.key)}>
                    Acknowledge
                  </button>
                </div>
              ))
            : "No missed alerts."}
        </div>
        {path && <QuietHours key={path} path={path} />}
        <h3>Desktop alerts</h3>
        <p>Notifications hide project names and message text.</p>
        <div className="runtime-actions">
          {["approval", "completion"].map((kind) => (
            <label key={kind}>
              <input
                type="checkbox"
                defaultChecked={saved("lintel.sound." + kind) === "on"}
                onChange={(e) => {
                  localStorage.setItem(
                    "lintel.sound." + kind,
                    e.target.checked ? "on" : "off",
                  );
                  if (e.target.checked) chime(kind);
                }}
              />{" "}
              {kind === "approval" ? "Approval" : "Completion"} sound
            </label>
          ))}
        </div>
        <button
          onClick={async () => {
            try {
              if (typeof Notification !== "function")
                return setStatus("Notifications unavailable in this browser.");
              setStatus("Waiting for browser permission…");
              const permission = await Notification.requestPermission();
              if (permission !== "granted")
                return setStatus(
                  "Permission " +
                    permission +
                    ". Allow notifications in site settings.",
                );
              new Notification("Lintel", { body: "Test notification" });
              setStatus("Permission granted. Test sent.");
            } catch {
              setStatus("Test failed. Check browser notification permissions.");
            }
          }}
        >
          Test notification
        </button>
        <p role="status">{status}</p>
      </Dialog>
    </>
  );
}
