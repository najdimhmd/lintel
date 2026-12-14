import { useEffect, useState } from "react";
import { Harness, type Project } from "@overbuilt/sdk";

const client = new Harness();
export function useProjects(enabled = true) {
  const [projects, setProjects] = useState<Project[] | null>();
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    setProjects(undefined);
    client.projects().then(
      (data) => {
        if (active) setProjects(data.projects);
      },
      () => {
        if (active) setProjects(null);
      },
    );
    return () => {
      active = false;
    };
  }, [enabled]);
  return projects;
}
