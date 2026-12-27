import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  isMobileWebView,
  openNativeLogin,
  requestNativeLogout,
  requestWebViewTicket,
} from '@/features/auth/services/mobileBridge'

describe('mobileBridge', () => {
  afterEach(() => {
    delete window.StrivaraNative
    delete window.flutter_inappwebview
    vi.restoreAllMocks()
  })

  it('detects WebView via StrivaraNative presence, not User-Agent', () => {
    Object.defineProperty(window.navigator, 'userAgent', {
      configurable: true,
      value: 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)',
    })
    expect(isMobileWebView()).toBe(false)

    window.StrivaraNative = {
      requestWebViewTicket: () => 'ticket',
      openNativeLogin: () => undefined,
      requestNativeLogout: () => undefined,
    }
    expect(isMobileWebView()).toBe(true)
  })

  it('detects flutter_inappwebview callHandler as WebView', () => {
    window.flutter_inappwebview = {
      callHandler: vi.fn<(...args: unknown[]) => Promise<unknown>>().mockResolvedValue('ok'),
    }
    expect(isMobileWebView()).toBe(true)
  })

  it('requestWebViewTicket reads StrivaraNative', async () => {
    window.StrivaraNative = {
      requestWebViewTicket: vi.fn<() => Promise<string>>().mockResolvedValue('  opaque-ticket  '),
      openNativeLogin: vi.fn<() => Promise<void> | void>(),
      requestNativeLogout: vi.fn<() => Promise<void> | void>(),
    }

    await expect(requestWebViewTicket()).resolves.toBe('opaque-ticket')
  })

  it('falls back to flutter_inappwebview StrivaraAuth handler', async () => {
    const callHandler = vi
      .fn<(...args: unknown[]) => Promise<unknown>>()
      .mockResolvedValue('from-inapp')
    window.flutter_inappwebview = { callHandler }

    await expect(requestWebViewTicket()).resolves.toBe('from-inapp')
    expect(callHandler).toHaveBeenCalledWith('StrivaraAuth', 'requestWebViewTicket')

    await openNativeLogin()
    expect(callHandler).toHaveBeenCalledWith('StrivaraAuth', 'openNativeLogin')

    await requestNativeLogout()
    expect(callHandler).toHaveBeenCalledWith('StrivaraAuth', 'requestNativeLogout')
  })

  it('rejects empty tickets', async () => {
    window.StrivaraNative = {
      requestWebViewTicket: () => '   ',
      openNativeLogin: () => undefined,
      requestNativeLogout: () => undefined,
    }
    await expect(requestWebViewTicket()).rejects.toThrow(/empty/i)
  })
})
