import { useState } from "react";
import { live } from "./live";

type RecordData = {
  id?: string;
  time?: number;
  t?: number;
  is_error?: boolean;
  type: string;
};
type EventRow = { key: number; record: RecordData; description: string };
type Stone = { id: string; title?: string; status: string; stage?: string };
type Feed = { rows: EventRow[] } | { stones: Stone[] } | { project: string };
export const activity = live<Feed>({ rows: [] });

function EventDetails({ row: { record, description } }: { row: EventRow }) {
  const [viewed, show] = useState(false);
  const failed = record.is_error || /error|failed/.test(record.type);
  const time = record.time
    ? new Date(record.time * 1000).toLocaleTimeString()
    : "+" + Number(record.t || 0).toFixed(1) + "s";
  return (
    <details
      className={failed ? "event error" : "event"}
      data-event-id={record.id}
      onToggle={(e) => {
        if (e.currentTarget.open) show(true);
      }}
    >
      <summary>
        <time>{time}</time>
        <span className="kind">{record.type.replaceAll("_", " ")}</span>
        <span className="description">{description}</span>
      </summary>
      {viewed && <pre>{JSON.stringify(record, null, 2)}</pre>}
    </details>
  );
}
export function Activity({ logs = false }: { logs?: boolean }) {
  const feed = activity.useValue();
  if (logs !== (location.pathname === "/logs")) return null;
  if ("project" in feed)
    return (
      <>
        <p>This project has separate builder and reviewer runs.</p>
        <a href={"/logs?project=" + encodeURIComponent(feed.project)}>
          Open project logs ↗
        </a>
      </>
    );
  if ("stones" in feed)
    return feed.stones.map((stone) => (
      <div
        key={stone.id}
        className="event milestone"
        data-status={stone.status}
      >
        <span>{stone.title || stone.id}</span>
        <small>{stone.status === "running" ? stone.stage : stone.status}</small>
      </div>
    ));
  return feed.rows.map((row) => <EventDetails key={row.key} row={row} />);
}
