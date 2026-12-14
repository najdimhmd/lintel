import { live } from "./live";

export const panel = live<"workspace" | "preview" | "changes">("workspace");
export const offline = live<string | null>(null);
export const runProgress = live("");
export const inspectorOpen = live(true);

export const runConfig = live({
  provider: "claude-code",
  id: "",
  effort: "high",
  select: (_provider: string, _id: string, _effort: string) => {},
  advanced: (_provider?: string) => {},
  model: "",
  summary: "",
  details: "",
  access: "",
  execution: "Docker",
});
