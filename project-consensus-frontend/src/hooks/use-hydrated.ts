import { useSyncExternalStore } from 'react';

const subscribe = () => () => {};

/** Render browser-only UI after hydration without mirroring a flag in state. */
export function useHydrated() {
  return useSyncExternalStore(subscribe, () => true, () => false);
}
