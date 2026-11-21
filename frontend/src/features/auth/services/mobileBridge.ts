/**
 * Typed contract between the SPA and the Strivara Mobile WebView host.
 *
 * Detection is **bridge presence**, never User-Agent. Vitest mocks this
 * module; Flutter injects either {@link StrivaraNativeBridge} or a
 * `flutter_inappwebview` handler named `StrivaraAuth`.
 */

export type NativeBridgeAction = 'requestWebViewTicket' | 'openNativeLogin' | 'requestNativeLogout'

/**
 * Preferred host surface: methods injected on `window.StrivaraNative`.
 * Return values may be plain or Promise-wrapped depending on the plugin.
 */
export interface StrivaraNativeBridge {
  requestWebViewTicket: () => Promise<string> | string
  openNativeLogin: () => Promise<void> | void
  requestNativeLogout: () => Promise<void> | void
}

interface FlutterInAppWebView {
  callHandler: (handlerName: string, ...args: unknown[]) => Promise<unknown>
}

declare global {
  interface Window {
    StrivaraNative?: StrivaraNativeBridge
    flutter_inappwebview?: FlutterInAppWebView
  }
}

/**
 * Whether the SPA is running inside the Strivara Mobile WebView host.
 *
 * @returns True when a native bridge object or InAppWebView handler exists.
 */
export function isMobileWebView(): boolean {
  if (typeof window === 'undefined') {
    return false
  }
  if (window.StrivaraNative != null) {
    return true
  }
  return typeof window.flutter_inappwebview?.callHandler === 'function'
}

/**
 * Asks the native host for a short-lived WebView exchange ticket.
 *
 * @returns Opaque ticket string (never reused after a failed exchange).
 * @throws When no bridge is present or the host returns an empty ticket.
 */
export async function requestWebViewTicket(): Promise<string> {
  const ticket = await invokeBridge('requestWebViewTicket')
  if (typeof ticket !== 'string' || ticket.trim().length === 0) {
    throw new Error('Native bridge returned an empty WebView ticket')
  }
  return ticket.trim()
}

/**
 * Opens the native login / settings surface (no SPA password form).
 */
export async function openNativeLogin(): Promise<void> {
  await invokeBridge('openNativeLogin')
}

/**
 * Asks the native host to perform full native+web logout (plan A-option).
 */
export async function requestNativeLogout(): Promise<void> {
  await invokeBridge('requestNativeLogout')
}

/**
 * Dispatches a bridge action to StrivaraNative or flutter_inappwebview.
 *
 * @param action - Bridge operation name.
 * @returns Host return value (ticket string or void).
 */
async function invokeBridge(action: NativeBridgeAction): Promise<unknown> {
  const native = typeof window !== 'undefined' ? window.StrivaraNative : undefined
  if (native) {
    const result = native[action]()
    return await Promise.resolve(result)
  }

  const inApp = typeof window !== 'undefined' ? window.flutter_inappwebview : undefined
  if (typeof inApp?.callHandler === 'function') {
    return await inApp.callHandler('StrivaraAuth', action)
  }

  throw new Error(`Native bridge is unavailable for action: ${action}`)
}
