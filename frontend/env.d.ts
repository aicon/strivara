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
   * @deprecated Prefer ticket exchange via `window.StrivaraNative`.
   */
  __strivaraNativeBootstrap?: {
    access_token: string
    csrf_token: string
    session_id: string
    token_type?: string
    expires_in?: number
    refresh_token_expires_in?: number
  }
  /**
   * Preferred Strivara Mobile bridge (webview_flutter / InAppWebView).
   * Presence of this object means {@link isMobileWebView} is true.
   */
  StrivaraNative?: {
    requestWebViewTicket: () => Promise<string> | string
    openNativeLogin: () => Promise<void> | void
    requestNativeLogout: () => Promise<void> | void
  }
  flutter_inappwebview?: {
    callHandler: (handlerName: string, ...args: unknown[]) => Promise<unknown>
  }
}

declare module '@fontsource-variable/inter'
