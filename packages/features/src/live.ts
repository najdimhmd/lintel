import { useSyncExternalStore } from "react";

// Watch controllers publish snapshots only when the underlying records change.
export function live<T>(initial: T) {
  let value = initial;
  const listeners = new Set<() => void>();
  function subscribe(listener: () => void) {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  }
  return {
    publish(next: T) {
      value = next;
      listeners.forEach((fn) => fn());
    },
    useValue() {
      return useSyncExternalStore(subscribe, () => value);
    },
  };
}
