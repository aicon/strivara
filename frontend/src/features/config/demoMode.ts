import { readonly, ref } from 'vue'

/** True once public server settings report a read-only demo. */
const demoMode = ref(false)

/**
 * Records the demo flag from public server settings.
 *
 * @param value - Whether the backend is in read-only demo mode.
 */
export function setDemoMode(value: boolean): void {
  demoMode.value = value
}

/**
 * Whether the running instance is a read-only demo.
 *
 * @returns The current flag. Safe to call before the settings request returns.
 */
export function isDemoMode(): boolean {
  return demoMode.value
}

/**
 * Reactive demo flag for templates.
 *
 * @returns A readonly ref that is true while demo mode is on.
 */
export function useDemoMode() {
  return { demoMode: readonly(demoMode) }
}
