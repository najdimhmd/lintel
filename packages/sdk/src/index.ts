export interface RunAction {
  action: "pause" | "pausing" | "resume";
  run: string;
  session: string;
  project: boolean;
  review: boolean;
  status: string;
  queued: number;
  budget?: number;
}
export interface Project {
  control?: RunAction | null;
  id: string;
  name: string;
  workspace: string;
  status: string;
  asking?: unknown;
  milestones: number;
  passed: number;
}
export interface Session {
  references?: string[];
  delivery_id?: string;
  spend?: number;
  unpriced?: boolean;
  snoozed_until?: number;
  reminder_due?: number;
  control?: RunAction | null;
  updated?: number;
  id: string;
  title: string;
  workspace: string;
  status: string;
  pinned?: boolean;
}
export interface Message {
  retried_as?:string;
  continuation?:string;
  id?: string;
  time?: number;
  run?: string;
  result?: { tool_calls?: number; turns?: number; cost_usd?: number };
  role: string;
  status: string;
  text: string;
  formatted?: [string, string, number?][];
  project_id?: string;
  retry_final?: boolean | string;
  delivery?: {
    title: string; command: string; budget: string; runtime?: string;
    preview_command?: string;
    preview?: { state: string; url?: string; message?: string };
  };
  attachments?: { name: string; file: string; type: string }[];
}

export class Harness {
  readonly baseUrl: string;
  constructor(baseUrl = "") {
    this.baseUrl = baseUrl;
  }
  async request<T>(path: string, body?: unknown, token?: string): Promise<T> {
    if (!path.startsWith("/api/"))
      throw new Error("Expected a Harness API path");
    const response = await fetch(
      this.baseUrl + path,
      body === undefined
        ? { cache: "no-store", signal: AbortSignal.timeout(15000) }
        : {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-Watch-Token": token ?? "",
            },
            body: JSON.stringify(body),
          },
    );
    const data = await response.json();
    if (!response.ok)
      throw new Error(
        data?.error || "Request failed (" + response.status + ")",
      );
    return data;
  }
  projects() {
    return this.request<{ projects: Project[] }>("/api/projects");
  }
  session(id: string) {
    return this.request<Session & { messages: Message[] }>(
      "/api/workspace/" + encodeURIComponent(id),
    );
  }
}
