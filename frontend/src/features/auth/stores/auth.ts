import { ref } from 'vue'
import { defineStore } from 'pinia'

import type { AuthTokenResponse } from '@/types'
import type { LoginResponse, User } from '@/features/auth/types'

import { useTelemetry } from '@/composables/useTelemetry'
import { useRealtime } from '@/composables/useRealtime'
import { getLocaleForBackendLanguage, loadLocaleMessages, setI18nLocale } from '@/i18n'
import { clearUserScopedStorage } from '@/lib/storage'
import { queryClient } from '@/plugins/vueQuery'
import { clearAuthTokens, setAuthTokens } from '@/services/authTokens'
import { HttpError } from '@/services/http'
import { queryKeys } from '@/services/queryKeys'
import { fetchCurrentUser } from '@/features/auth/services/profile'
import { isDemoMode } from '@/features/config/demoMode'
import {
  isMobileWebView,
  requestNativeLogout,
  requestWebViewTicket,
} from '@/features/auth/services/mobileBridge'
import {
  exchangeWebViewTicket,
  loginWithPassword,
  logoutSession,
  refreshSession,
  verifyMfaLogin,
} from '@/features/auth/services/session'

export interface AuthCompletedResult {
  status: 'authenticated'
  user: User
}

export interface MfaRequiredResult {
  status: 'mfa-required'
  username: string
}

export type LoginResult = AuthCompletedResult | MfaRequiredResult

/** Max new tickets after a failed/lost exchange (never reuse the same ticket). */
const WEBVIEW_TICKET_ATTEMPTS = 2

/**
 * Checks whether an auth error is an expected, non-reportable outcome (an
 * unauthenticated or absent session) rather than a real fault worth capturing.
 *
 * @param error - The caught error.
 * @returns Whether the error is an expected 401/404 auth response.
 */
function isExpectedAuthError(error: unknown): boolean {
  return error instanceof HttpError && [401, 404].includes(error.status)
}

let restorePromise: Promise<void> | null = null
let exchangePromise: Promise<boolean> | null = null
let exchangeGeneration = 0

let accountLocaleReady: Promise<void> = Promise.resolve()

/**
 * Holds the signed-in user's language until the initial locale is on screen.
 *
 * The cookie refresh runs beside the locale download. Without this gate the
 * profile could apply the account language and the initial locale could then
 * overwrite it. Call the returned function after `setI18nLocale(initial)`.
 *
 * @returns Releases the account-language switch.
 */
export function holdAccountLocaleUntilInitial(): () => void {
  let release = (): void => {}
  accountLocaleReady = new Promise<void>((resolve) => {
    release = resolve
  })
  return release
}

/**
 * Applies the authenticated user's preferred backend language when v2 supports it.
 *
 * @param nextUser - Hydrated authenticated user.
 */
async function applyPreferredLocale(nextUser: User): Promise<void> {
  await accountLocaleReady
  const locale = getLocaleForBackendLanguage(nextUser.preferredLanguage)
  if (!locale) {
    return
  }
  await loadLocaleMessages(locale)
  setI18nLocale(locale)
}

/**
 * Checks whether a login response is an MFA challenge.
 *
 * @param response - Login response from the backend.
 * @returns Whether MFA is required.
 */
function isMfaRequiredResponse(
  response: LoginResponse,
): response is Extract<LoginResponse, { mfa_required: true }> {
  return 'mfa_required' in response && response.mfa_required === true
}

/**
 * Authentication *session authority* for the app shell. The store owns only
 * client-side session state (`isAuthenticated`, `sessionId`, `isReady`) plus
 * the credential lifecycle (login, refresh, logout). The authenticated user's
 * profile is **server state**: it is seeded into the TanStack Query cache here
 * and read everywhere through {@link useCurrentUser}, so Pinia is never a
 * server cache and there is a single source of truth for the user.
 */
export const useAuthStore = defineStore('auth', () => {
  const sessionId = ref<string | null>(null)
  const isReady = ref(false)
  const isAuthenticated = ref(false)
  /** When true, WebView must not auto-request tickets (native logout in flight). */
  const suppressAutoTicket = ref(false)

  /**
   * Completes a token response by storing tokens and hydrating the profile.
   * The resolved profile is written to the Query cache (the canonical read
   * path) rather than held on the store.
   *
   * @param response - Token response from login, MFA, or refresh.
   * @returns Authenticated result containing the current user.
   */
  async function completeTokenLogin(response: AuthTokenResponse): Promise<AuthCompletedResult> {
    setAuthTokens(response.access_token, response.csrf_token)
    sessionId.value = response.session_id
    let nextUser: User
    try {
      nextUser = await fetchCurrentUser()
    } catch (error) {
      // The tokens are valid but the profile fetch failed. Never leave tokens
      // in memory with no resolved user — reset to a clean logged-out state so
      // the UI doesn't get stuck half-authenticated.
      clearLocalSession()
      throw error
    }
    // Seed the Query cache so useCurrentUser() resolves without a redundant
    // fetch; the store stays out of the server-state business beyond this.
    queryClient.setQueryData(queryKeys.currentUser(), nextUser)
    isAuthenticated.value = true
    isReady.value = true
    // The account language is display work. It waits for the initial locale,
    // then loads without holding the session or the first paint.
    // Demo keeps the language the visitor already chose in the browser.
    // The account's preferred language is not written back, and the websocket
    // ticket is a POST the read-only guard would refuse.
    if (!isDemoMode()) {
      void applyPreferredLocale(nextUser).catch((error: unknown) => {
        useTelemetry().captureError(error, { scope: 'applyPreferredLocale' })
      })
      useRealtime().connect()
    }
    return { status: 'authenticated', user: nextUser }
  }

  /**
   * Authenticates with username/password.
   *
   * @param username - Username supplied by the user.
   * @param password - Password supplied by the user.
   * @returns Login result, including an MFA-required state when needed.
   * @throws {HttpError} When credentials are invalid or auth is unavailable.
   */
  async function login(username: string, password: string): Promise<LoginResult> {
    const response = await loginWithPassword(username, password)

    if (isMfaRequiredResponse(response)) {
      return { status: 'mfa-required', username: response.username }
    }

    const result = await completeTokenLogin(response)
    useTelemetry().trackEvent('login_succeeded', { method: 'password' })
    return result
  }

  /**
   * Completes a pending MFA login.
   *
   * @param username - Username returned by the MFA challenge.
   * @param mfaCode - TOTP or backup code.
   * @returns Authenticated result containing the current user.
   * @throws {HttpError} When the MFA code is invalid or expired.
   */
  async function verifyMfa(username: string, mfaCode: string): Promise<AuthCompletedResult> {
    const result = await completeTokenLogin(await verifyMfaLogin({ username, mfa_code: mfaCode }))
    useTelemetry().trackEvent('login_succeeded', { method: 'mfa' })
    return result
  }

  /**
   * Single-flight WebView ticket exchange with stale-generation guard.
   *
   * Never retries the same ticket. On failure asks the bridge for a new ticket
   * up to {@link WEBVIEW_TICKET_ATTEMPTS} times. An older in-flight generation
   * must not call {@link completeTokenLogin} after a newer exchange started.
   *
   * @returns Whether a web session was established.
   */
  async function exchangeFromNativeTicket(): Promise<boolean> {
    if (suppressAutoTicket.value || !isMobileWebView()) {
      return false
    }

    if (exchangePromise) {
      return exchangePromise
    }

    const generation = ++exchangeGeneration
    exchangePromise = (async () => {
      for (let attempt = 0; attempt < WEBVIEW_TICKET_ATTEMPTS; attempt += 1) {
        if (generation !== exchangeGeneration || suppressAutoTicket.value) {
          return false
        }
        try {
          const ticket = await requestWebViewTicket()
          if (generation !== exchangeGeneration || suppressAutoTicket.value) {
            return false
          }
          const tokens = await exchangeWebViewTicket(ticket)
          if (generation !== exchangeGeneration || suppressAutoTicket.value) {
            return false
          }
          await completeTokenLogin(tokens)
          useTelemetry().trackEvent('login_succeeded', { method: 'webview_ticket' })
          return true
        } catch (error: unknown) {
          if (generation !== exchangeGeneration) {
            return false
          }
          if (!isExpectedAuthError(error)) {
            useTelemetry().captureError(error, {
              scope: 'exchangeFromNativeTicket',
              attempt,
            })
          }
          // Next loop iteration requests a *new* ticket — never reuse.
        }
      }
      return false
    })().finally(() => {
      if (generation === exchangeGeneration) {
        exchangePromise = null
      }
    })

    return exchangePromise
  }

  /**
   * Restores a session after page reload using the HTTP-only refresh cookie,
   * legacy native bootstrap tokens, or a WebView ticket exchange.
   */
  async function restoreSession(): Promise<void> {
    if (isReady.value) {
      return
    }

    restorePromise ??= (async () => {
      const boot = window.__strivaraNativeBootstrap
      if (boot?.access_token && boot.csrf_token && boot.session_id) {
        delete window.__strivaraNativeBootstrap
        try {
          await completeTokenLogin({
            access_token: boot.access_token,
            csrf_token: boot.csrf_token,
            session_id: boot.session_id,
            token_type: 'bearer',
            expires_in: boot.expires_in ?? 900,
            refresh_token_expires_in: boot.refresh_token_expires_in ?? 604800,
          })
          return
        } catch (error: unknown) {
          if (!isExpectedAuthError(error)) {
            useTelemetry().captureError(error, { scope: 'restoreSession.nativeBootstrap' })
          }
          // Fall through to cookie refresh / ticket exchange.
        }
      }

      try {
        await completeTokenLogin(await refreshSession())
      } catch (error: unknown) {
        clearLocalSession()
        if (!isExpectedAuthError(error)) {
          useTelemetry().captureError(error, { scope: 'restoreSession' })
        }
        if (isMobileWebView() && !suppressAutoTicket.value) {
          await exchangeFromNativeTicket()
        }
      }
    })().finally(() => {
      isReady.value = true
      restorePromise = null
    })

    await restorePromise
  }

  /**
   * Clears local auth state without contacting the backend. Clearing the Query
   * cache also drops the cached user profile, keeping a single source of truth.
   */
  function clearLocalSession(): void {
    isAuthenticated.value = false
    sessionId.value = null
    clearAuthTokens()
    clearUserScopedStorage()
    useRealtime().disconnect()
    queryClient.clear()
  }

  /**
   * Handles a terminal session expiry signalled by the HTTP layer (a
   * mid-session token refresh that failed). Clears local auth state and
   * reports whether a user had been authenticated, so the caller can decide
   * whether to redirect to the login screen.
   *
   * @returns Whether a user session was active when it expired.
   */
  function handleSessionExpired(): boolean {
    const wasAuthenticated = isAuthenticated.value
    clearLocalSession()
    isReady.value = true
    return wasAuthenticated
  }

  /**
   * After a failed web refresh in the Mobile WebView, try a fresh ticket
   * exchange before showing the static gate. Desktop callers should not use
   * this — they go straight to login.
   *
   * @returns Whether recovery succeeded.
   */
  async function tryRecoverWebViewSession(): Promise<boolean> {
    if (!isMobileWebView() || suppressAutoTicket.value) {
      return false
    }
    clearLocalSession()
    return exchangeFromNativeTicket()
  }

  /**
   * Logs out from the backend and always clears local auth state.
   *
   * In the Mobile WebView (plan A-option) delegates to
   * {@link requestNativeLogout} so Flutter revokes native + child web sessions
   * in one step and does not auto-ticket mid-teardown.
   */
  async function logout(): Promise<void> {
    if (isMobileWebView()) {
      suppressAutoTicket.value = true
      exchangeGeneration += 1
      exchangePromise = null
      try {
        await requestNativeLogout()
      } catch (error) {
        useTelemetry().captureError(error, { scope: 'logout.native' })
      } finally {
        clearLocalSession()
        isReady.value = true
        useTelemetry().trackEvent('logout')
      }
      return
    }

    try {
      await logoutSession()
    } catch (error) {
      if (!isExpectedAuthError(error)) {
        useTelemetry().captureError(error, { scope: 'logout' })
      }
    } finally {
      clearLocalSession()
      isReady.value = true
      useTelemetry().trackEvent('logout')
    }
  }

  return {
    sessionId,
    isReady,
    isAuthenticated,
    suppressAutoTicket,
    completeTokenLogin,
    login,
    verifyMfa,
    restoreSession,
    exchangeFromNativeTicket,
    tryRecoverWebViewSession,
    handleSessionExpired,
    logout,
  }
})
