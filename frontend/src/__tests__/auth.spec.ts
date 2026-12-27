import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import type { AuthTokenResponse } from '@/types'
import type { User } from '@/features/auth/types'

import { clearAuthTokens, setAuthTokens } from '@/services/authTokens'
import { HttpError } from '@/services/http'
import { queryKeys } from '@/services/queryKeys'
import { fetchCurrentUser } from '@/features/auth/services/profile'
import {
  exchangeWebViewTicket,
  loginWithPassword,
  logoutSession,
  refreshSession,
  verifyMfaLogin,
} from '@/features/auth/services/session'
import {
  isMobileWebView,
  requestNativeLogout,
  requestWebViewTicket,
} from '@/features/auth/services/mobileBridge'
import { queryClient } from '@/plugins/vueQuery'
import { useAuthStore } from '@/features/auth/stores/auth'

vi.mock('@/services/authTokens', () => ({
  clearAuthTokens: vi.fn<typeof clearAuthTokens>(),
  setAuthTokens: vi.fn<typeof setAuthTokens>(),
}))

vi.mock('@/features/auth/services/profile', () => ({
  fetchCurrentUser: vi.fn<typeof fetchCurrentUser>(),
}))

vi.mock('@/features/auth/services/session', () => ({
  loginWithPassword: vi.fn<typeof loginWithPassword>(),
  logoutSession: vi.fn<typeof logoutSession>(),
  refreshSession: vi.fn<typeof refreshSession>(),
  verifyMfaLogin: vi.fn<typeof verifyMfaLogin>(),
  exchangeWebViewTicket: vi.fn<typeof exchangeWebViewTicket>(),
}))

vi.mock('@/features/auth/services/mobileBridge', () => ({
  isMobileWebView: vi.fn<() => boolean>(() => false),
  requestWebViewTicket: vi.fn<() => Promise<string>>(),
  openNativeLogin: vi.fn<() => Promise<void> | void>(),
  requestNativeLogout: vi.fn<() => Promise<void> | void>(),
}))

const realtimeConnect = vi.fn<() => void>()
const realtimeDisconnect = vi.fn<() => void>()
vi.mock('@/composables/useRealtime', () => ({
  useRealtime: () => ({ connect: realtimeConnect, disconnect: realtimeDisconnect }),
}))

const tokenResponse: AuthTokenResponse = {
  session_id: 'session-1',
  access_token: 'access-token',
  csrf_token: 'csrf-token',
  token_type: 'bearer',
  expires_in: 900,
  refresh_token_expires_in: 604_800,
}

const authUser: User = {
  id: 1,
  name: 'Demo User',
  username: 'demo',
  email: 'demo@example.com',
  preferredLanguage: 'en',
  accessType: 'user',
  active: true,
  mfaEnabled: false,
  avatarUrl: null,
  isStravaLinked: false,
  isGarminConnectLinked: false,
  isGoogleHealthLinked: false,
  hasLocalPassword: true,
  units: 'metric',
  currency: 'euro',
  firstDayOfWeek: 'sunday',
}

describe('auth store', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
    queryClient.clear()
  })

  it('returns an MFA-required state without storing tokens', async () => {
    vi.mocked(loginWithPassword).mockResolvedValue({
      mfa_required: true,
      username: 'demo',
      message: 'MFA verification required',
    })

    const auth = useAuthStore()
    const result = await auth.login('demo', 'password123')

    expect(result).toEqual({ status: 'mfa-required', username: 'demo' })
    expect(setAuthTokens).not.toHaveBeenCalled()
    expect(fetchCurrentUser).not.toHaveBeenCalled()
    expect(auth.isAuthenticated).toBe(false)
  })

  it('hydrates the user after successful login', async () => {
    vi.mocked(loginWithPassword).mockResolvedValue(tokenResponse)
    vi.mocked(fetchCurrentUser).mockResolvedValue(authUser)

    const auth = useAuthStore()
    const result = await auth.login('demo', 'password123')

    expect(result).toEqual({ status: 'authenticated', user: authUser })
    expect(setAuthTokens).toHaveBeenCalledWith('access-token', 'csrf-token')
    expect(auth.sessionId).toBe('session-1')
    expect(queryClient.getQueryData(queryKeys.currentUser())).toEqual(authUser)
    expect(auth.isAuthenticated).toBe(true)
    expect(realtimeConnect).toHaveBeenCalled()
    expect(auth.isReady).toBe(true)
  })

  it('clears local auth state when restore has no valid refresh session', async () => {
    vi.mocked(refreshSession).mockRejectedValue(new HttpError(401, 'Unauthorized'))

    const auth = useAuthStore()
    await auth.restoreSession()

    expect(clearAuthTokens).toHaveBeenCalled()
    expect(queryClient.getQueryData(queryKeys.currentUser())).toBeUndefined()
    expect(auth.isAuthenticated).toBe(false)
    expect(auth.sessionId).toBeNull()
    expect(auth.isReady).toBe(true)
  })

  it('restores from window.__strivaraNativeBootstrap without cookie refresh', async () => {
    window.__strivaraNativeBootstrap = {
      access_token: 'access-token',
      csrf_token: 'csrf-token',
      session_id: 'session-1',
      expires_in: 900,
      refresh_token_expires_in: 604_800,
    }
    vi.mocked(fetchCurrentUser).mockResolvedValue(authUser)

    const auth = useAuthStore()
    await auth.restoreSession()

    expect(refreshSession).not.toHaveBeenCalled()
    expect(setAuthTokens).toHaveBeenCalledWith('access-token', 'csrf-token')
    expect(auth.isAuthenticated).toBe(true)
    expect(auth.sessionId).toBe('session-1')
    expect(window.__strivaraNativeBootstrap).toBeUndefined()
  })

  it('logs out remotely and clears local auth state', async () => {
    vi.mocked(loginWithPassword).mockResolvedValue(tokenResponse)
    vi.mocked(fetchCurrentUser).mockResolvedValue(authUser)
    vi.mocked(logoutSession).mockResolvedValue({ message: 'Logout successful' })

    const auth = useAuthStore()
    await auth.login('demo', 'password123')
    await auth.logout()

    expect(logoutSession).toHaveBeenCalled()
    expect(clearAuthTokens).toHaveBeenCalled()
    expect(queryClient.getQueryData(queryKeys.currentUser())).toBeUndefined()
    expect(auth.sessionId).toBeNull()
    expect(auth.isAuthenticated).toBe(false)
    expect(realtimeDisconnect).toHaveBeenCalled()
  })

  it('clears user-scoped storage while preserving device preferences on logout', async () => {
    localStorage.setItem('strivara:activity-draft', JSON.stringify({ name: 'Morning ride' }))
    localStorage.setItem('strivara:theme', JSON.stringify('dark'))
    localStorage.setItem('strivara:locale', JSON.stringify('en'))
    vi.mocked(loginWithPassword).mockResolvedValue(tokenResponse)
    vi.mocked(fetchCurrentUser).mockResolvedValue(authUser)
    vi.mocked(logoutSession).mockResolvedValue({ message: 'Logout successful' })

    const auth = useAuthStore()
    await auth.login('demo', 'password123')
    await auth.logout()

    expect(localStorage.getItem('strivara:activity-draft')).toBeNull()
    expect(localStorage.getItem('strivara:theme')).toBe(JSON.stringify('dark'))
    expect(localStorage.getItem('strivara:locale')).toBe(JSON.stringify('en'))
  })

  it('clears auth state on session expiry and reports the prior status', async () => {
    vi.mocked(loginWithPassword).mockResolvedValue(tokenResponse)
    vi.mocked(fetchCurrentUser).mockResolvedValue(authUser)

    const auth = useAuthStore()
    await auth.login('demo', 'password123')

    expect(auth.handleSessionExpired()).toBe(true)
    expect(clearAuthTokens).toHaveBeenCalled()
    expect(queryClient.getQueryData(queryKeys.currentUser())).toBeUndefined()
    expect(auth.isAuthenticated).toBe(false)
    expect(auth.isReady).toBe(true)

    // Already cleared — a second signal reports no active session.
    expect(auth.handleSessionExpired()).toBe(false)
  })

  it('exchanges a native WebView ticket into a web session', async () => {
    vi.mocked(isMobileWebView).mockReturnValue(true)
    vi.mocked(requestWebViewTicket).mockResolvedValue('ticket-1')
    vi.mocked(exchangeWebViewTicket).mockResolvedValue(tokenResponse)
    vi.mocked(fetchCurrentUser).mockResolvedValue(authUser)

    const auth = useAuthStore()
    await expect(auth.exchangeFromNativeTicket()).resolves.toBe(true)

    expect(requestWebViewTicket).toHaveBeenCalledTimes(1)
    expect(exchangeWebViewTicket).toHaveBeenCalledWith('ticket-1')
    expect(auth.isAuthenticated).toBe(true)
    expect(setAuthTokens).toHaveBeenCalledWith('access-token', 'csrf-token')
  })

  it('requests a new ticket after a failed exchange and never reuses the first', async () => {
    vi.mocked(isMobileWebView).mockReturnValue(true)
    vi.mocked(requestWebViewTicket)
      .mockResolvedValueOnce('ticket-a')
      .mockResolvedValueOnce('ticket-b')
    vi.mocked(exchangeWebViewTicket)
      .mockRejectedValueOnce(new HttpError(401, 'Unauthorized', 'consumed', 'ticket-consumed'))
      .mockResolvedValueOnce(tokenResponse)
    vi.mocked(fetchCurrentUser).mockResolvedValue(authUser)

    const auth = useAuthStore()
    await expect(auth.exchangeFromNativeTicket()).resolves.toBe(true)

    expect(requestWebViewTicket).toHaveBeenCalledTimes(2)
    expect(exchangeWebViewTicket).toHaveBeenNthCalledWith(1, 'ticket-a')
    expect(exchangeWebViewTicket).toHaveBeenNthCalledWith(2, 'ticket-b')
    expect(auth.isAuthenticated).toBe(true)
  })

  it('coalesces concurrent exchanges into a single flight', async () => {
    vi.mocked(isMobileWebView).mockReturnValue(true)
    let releaseTicket!: (value: string) => void
    vi.mocked(requestWebViewTicket).mockImplementation(
      () =>
        new Promise<string>((resolve) => {
          releaseTicket = resolve
        }),
    )
    vi.mocked(exchangeWebViewTicket).mockResolvedValue(tokenResponse)
    vi.mocked(fetchCurrentUser).mockResolvedValue(authUser)

    const auth = useAuthStore()
    const first = auth.exchangeFromNativeTicket()
    const second = auth.exchangeFromNativeTicket()
    releaseTicket('shared-ticket')
    await expect(Promise.all([first, second])).resolves.toEqual([true, true])

    expect(requestWebViewTicket).toHaveBeenCalledTimes(1)
    expect(exchangeWebViewTicket).toHaveBeenCalledTimes(1)
  })

  it('uses requestNativeLogout in Mobile WebView and skips logoutSession', async () => {
    vi.mocked(isMobileWebView).mockReturnValue(true)
    vi.mocked(requestNativeLogout).mockResolvedValue(undefined)
    vi.mocked(loginWithPassword).mockResolvedValue(tokenResponse)
    vi.mocked(fetchCurrentUser).mockResolvedValue(authUser)

    const auth = useAuthStore()
    await auth.login('demo', 'password123')
    await auth.logout()

    expect(requestNativeLogout).toHaveBeenCalled()
    expect(logoutSession).not.toHaveBeenCalled()
    expect(auth.suppressAutoTicket).toBe(true)
    expect(auth.isAuthenticated).toBe(false)
  })

  it('falls back to ticket exchange when cookie restore fails in WebView', async () => {
    vi.mocked(isMobileWebView).mockReturnValue(true)
    vi.mocked(refreshSession).mockRejectedValue(new HttpError(401, 'Unauthorized'))
    vi.mocked(requestWebViewTicket).mockResolvedValue('boot-ticket')
    vi.mocked(exchangeWebViewTicket).mockResolvedValue(tokenResponse)
    vi.mocked(fetchCurrentUser).mockResolvedValue(authUser)

    const auth = useAuthStore()
    await auth.restoreSession()

    expect(auth.isAuthenticated).toBe(true)
    expect(exchangeWebViewTicket).toHaveBeenCalledWith('boot-ticket')
  })
})
