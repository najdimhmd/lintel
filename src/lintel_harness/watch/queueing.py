"""Queue transitions run under the owning Studio's session lock."""
import math
import subprocess
import time
import uuid


def branch(workspace):
    for args in (["symbolic-ref", "--quiet", "--short", "HEAD"], ["rev-parse", "HEAD"]):
        try:
            result = subprocess.run(["git", *args], cwd=workspace, capture_output=True,
                                    timeout=2, text=True)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode == 0:
            return result.stdout.strip()
    return None


def cancel_tree(state, key, reason="cancelled"):
    rows = {m["id"]: m for m in state["messages"]}
    state["queue"].remove(key)
    rows[key]["status"] = reason
    for child in state["queue"][:]:
        if child in state["queue"] and rows[child].get("requires") == key:
            cancel_tree(state, child)


def dispatch(state):
    """Return the first eligible turn, leaving held turns in place."""
    rows = {m["id"]: m for m in state["messages"]}
    for key in state["queue"][:]:
        expires = rows[key].get("expires")
        if key in state["queue"] and expires and expires <= time.time():
            cancel_tree(state, key, "expired")
    current = branch(state["workspace"]) if state["queue"] else None
    for index, key in enumerate(state["queue"]):
        row = rows[key]
        required = row.get("requires")
        if row.get("held") or (required and rows.get(required, {}).get("status") != "completed"):
            continue
        if row.get("queued_branch", current) != current:
            row["branch_change"] = current or "(no branch)"
            continue
        row.pop("branch_change", None)
        row.update(queue_position=index, started=time.time())
        return state["queue"].pop(index)
    return None


def redirect(state, old, new):
    for child in state["messages"]:
        if child["id"] in state["queue"] and child.get("requires") == old:
            child["requires"] = new


def change(state, body):
    key, action = body.get("run"), body.get("action")
    queue = state["queue"]
    rows = {m["id"]: m for m in state["messages"] if m.get("role") == "user"}
    if not isinstance(key, str) or key not in rows:
        raise ValueError("Unknown request.")
    row = rows[key]
    value = body.get("value")
    if action == "retry":
        if (row.get("status") != "failed" or row.get("retried_as") or len(queue) >= 10
                or len(state["messages"]) >= 200 or not row.get("options")):
            raise ValueError("This request cannot be retried.")
        retry = {k: row[k] for k in ("text", "options", "attachments", "guided", "shipping",
                                    "queued_branch", "feedback", "retry_final", "ceiling",
                                    "continuation", "replay_brief") if k in row}
        retry.update(id=uuid.uuid4().hex, role="user", status="queued", time=time.time())
        row["retried_as"] = retry["id"]
        state["messages"].append(retry)
        redirect(state, key, retry["id"])
        queue.insert(row.get("queue_position", 0), retry["id"])
    elif key not in queue:
        raise ValueError("This request is no longer queued.")
    elif action == "front":
        queue.remove(key)
        queue.insert(0, key)
    elif action == "edit":
        limit = 24000 if row["options"]["mode"] == "project" else 100000
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise ValueError(f"Enter a prompt up to {limit} characters.")
        row["text"] = value
    elif action in ("hold", "release"):
        row["held"] = action == "hold"
    elif action == "requires":
        if not isinstance(value, str):
            raise ValueError("Choose a prerequisite turn.")
        if value:
            ancestor = value
            seen = {key}
            while ancestor:
                if ancestor not in rows or ancestor in seen or rows[ancestor]["status"] not in {
                        "completed", "running", "queued"}:
                    raise ValueError("Choose a valid prerequisite without a cycle.")
                seen.add(ancestor)
                ancestor = rows[ancestor].get("requires")
        row["requires"] = value or None
    elif action == "expires":
        if value is not None and (not isinstance(value, (float, int)) or not math.isfinite(value)
                                  or value <= time.time()):
            raise ValueError("Choose a future time.")
        row["expires"] = value
    elif action == "confirm":
        current = branch(state["workspace"])
        if value != row.get("branch_change") or value != (current or "(no branch)"):
            raise ValueError("Branch changed again. Refresh the queue.")
        row["queued_branch"] = current
        del row["branch_change"]
    elif action == "discard":
        cancel_tree(state, key)
    else:
        raise ValueError("Unknown queue action.")
    if sum(len(m.get("text", "")) for m in state["messages"]) > 900_000:
        raise ValueError("Conversation is full.")
