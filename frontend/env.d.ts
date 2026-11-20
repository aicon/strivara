/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Bootstrap origin for API calls (e.g. `/api/v1`). Defaults same-origin. */
  readonly VITE_API_URL?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}

interface Window {
  env?: {
    /** Runtime backend host injected by `/env.js`. */
    STRIVARA_HOST?: string
    /**
     * When `true`, hide the footer Ko-fi link and its leading separator.
     * Injected by `/env.js` from `DISABLE_SPONZOR_URL` (default off).
     */
    DISABLE_SPONZOR_URL?: string
  }
  /**
   * Injected by Strivara Mobile WebView before SPA boot so one native login
   * can restore the web session without a second password form.
   */
  __strivaraNativeBootstrap?: {
    access_token: string
    csrf_token: string
    session_id: string
    token_type?: string
    expires_in?: number
    refresh_token_expires_in?: number
  }
}

declare module '@fontsource-variable/inter'
