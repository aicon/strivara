import { readonly, ref } from 'vue'

import { getStorageItem, setStorageItem } from '@/lib/storage'

const STORAGE_KEY = 'theme'

/** Saved choice. `system` follows the device appearance. */
export type ThemePreference = 'system' | 'light' | 'dark'

/** The appearance actually painted. */
export type Theme = 'light' | 'dark'

/**
 * Header and bottom-bar colour (`--card` in `main.css`). Also the
 * `theme-color` meta value. Keep these in sync with the inline script in
 * `index.html`.
 */
const CHROME: Record<Theme, string> = {
  light: '#ffffff',
  dark: '#27272a',
}

/** Page background (`--background` in `main.css`). Same sync rule as CHROME. */
const PAGE: Record<Theme, string> = {
  light: '#f0f7fa',
  dark: '#18181b',
}

const preference = ref<ThemePreference>('system')
const theme = ref<Theme>('light')
let initialized = false
let media: MediaQueryList | null = null

/**
 * Resolves a saved choice against the current system appearance.
 *
 * @param value - The stored preference.
 * @returns The theme to paint.
 */
function resolveTheme(value: ThemePreference): Theme {
  if (value === 'light' || value === 'dark') {
    return value
  }
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

/**
 * Reads a stored preference, treating anything unexpected as system.
 *
 * @param stored - The value read from storage.
 * @returns A usable preference.
 */
function normalizePreference(stored: unknown): ThemePreference {
  if (stored === 'light' || stored === 'dark' || stored === 'system') {
    return stored
  }
  return 'system'
}

/**
 * Applies a resolved theme to the document and the browser chrome.
 *
 * @param value - The theme to paint.
 */
function paint(value: Theme): void {
  const root = document.documentElement
  theme.value = value
  root.classList.toggle('dark', value === 'dark')
  root.dataset.theme = value
  root.style.colorScheme = value
  root.style.backgroundColor = PAGE[value]
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', CHROME[value])
}

/**
 * Applies a preference and stores the resolved theme on the reactive state.
 *
 * @param value - The preference to apply.
 */
function applyPreference(value: ThemePreference): void {
  preference.value = value
  paint(resolveTheme(value))
}

/**
 * Follows later system changes while the choice is `system`.
 */
function onSystemThemeChange(): void {
  if (preference.value === 'system') {
    paint(resolveTheme('system'))
  }
}

/**
 * Resolves and applies the initial theme synchronously. Call once, as early
 * as possible during bootstrap. The inline script in `index.html` has already
 * painted the same choice; this attaches the live system listener.
 */
export function initTheme(): void {
  if (initialized) {
    return
  }
  initialized = true

  applyPreference(normalizePreference(getStorageItem<unknown>(STORAGE_KEY)))
  media = window.matchMedia('(prefers-color-scheme: dark)')
  media.addEventListener('change', onSystemThemeChange)
}

/**
 * Light, dark, and system appearance.
 *
 * @returns The saved preference, the painted theme, and `setPreference`.
 */
export function useTheme() {
  /**
   * Sets and persists the theme choice.
   *
   * @param value - `system` follows the device; `light` and `dark` are fixed.
   */
  function setPreference(value: ThemePreference): void {
    applyPreference(value)
    setStorageItem(STORAGE_KEY, value)
  }

  return {
    preference: readonly(preference),
    theme: readonly(theme),
    setPreference,
  }
}
