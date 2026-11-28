import { readonly, ref } from 'vue'

import { getStorageItem, setStorageItem } from '@/lib/storage'

const STORAGE_KEY = 'theme'

/** Saved choice. `system` follows the device appearance. */
export type ThemePreference = 'system' | 'light' | 'dark'

/** The appearance actually painted. */
export type Theme = 'light' | 'dark'

/**
 * Page background (`--background` in `main.css`) and the browser-chrome
 * colour. Chrome on Android ignores a white `theme-color` and will not
 * repaint the navigation bar if an existing tag is only edited, so these
 * values are written onto fresh meta tags. Keep them in sync with the inline
 * script in `index.html`.
 */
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
 * Replaces every `theme-color` tag. Editing one in place does not move the
 * Android navigation bar. System mode uses a media query on each tag so the
 * bar follows the device without waiting for a script.
 *
 * @param value - The saved preference.
 */
function replaceThemeColor(value: ThemePreference): void {
  document.querySelectorAll('meta[name="theme-color"]').forEach((el) => el.remove())

  const add = (content: string, media?: string): void => {
    const meta = document.createElement('meta')
    meta.name = 'theme-color'
    meta.content = content
    if (media) {
      meta.media = media
    }
    document.head.appendChild(meta)
  }

  if (value === 'light') {
    add(PAGE.light)
    return
  }
  if (value === 'dark') {
    add(PAGE.dark)
    return
  }
  add(PAGE.dark, '(prefers-color-scheme: dark)')
  add(PAGE.light, '(prefers-color-scheme: light)')
}

/**
 * Applies a preference to the document and the browser chrome.
 *
 * @param value - The preference to paint.
 */
function paint(value: ThemePreference): void {
  const resolved = resolveTheme(value)
  const root = document.documentElement
  theme.value = resolved
  root.classList.toggle('dark', resolved === 'dark')
  root.dataset.theme = resolved
  // `light dark` lets the Android navigation bar follow the device. A forced
  // value locks it, which is what Light and Dark are for.
  root.style.colorScheme = value === 'system' ? 'light dark' : value
  root.style.backgroundColor = PAGE[resolved]
  replaceThemeColor(value)
}

/**
 * Applies a preference and stores the resolved theme on the reactive state.
 *
 * @param value - The preference to apply.
 */
function applyPreference(value: ThemePreference): void {
  preference.value = value
  paint(value)
}

/**
 * Follows later system changes while the choice is `system`.
 */
function onSystemThemeChange(): void {
  if (preference.value === 'system') {
    paint('system')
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
