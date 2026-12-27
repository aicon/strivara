import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'

import MobileWebViewGateView from '@/features/auth/views/MobileWebViewGateView.vue'
import { openNativeLogin } from '@/features/auth/services/mobileBridge'
import i18n from '@/i18n'

vi.mock('@/features/auth/services/mobileBridge', () => ({
  openNativeLogin: vi.fn<() => Promise<void>>().mockResolvedValue(undefined),
}))

vi.mock('@/features/config/composables/useAppConfig', () => ({
  useAppConfig: () => ({
    config: { branding: { appName: 'Strivara' } },
  }),
}))

vi.mock('@/composables/useTelemetry', () => ({
  useTelemetry: () => ({
    captureError: vi.fn<(...args: unknown[]) => void>(),
    trackEvent: vi.fn<(...args: unknown[]) => void>(),
  }),
}))

describe('MobileWebViewGateView', () => {
  afterEach(() => {
    vi.clearAllMocks()
  })

  it('renders without a password field and opens native login', async () => {
    const wrapper = mount(MobileWebViewGateView, {
      global: { plugins: [i18n] },
    })

    expect(wrapper.find('[data-testid="mobile-webview-gate"]').exists()).toBe(true)
    expect(wrapper.find('input[type="password"]').exists()).toBe(false)
    expect(wrapper.find('input').exists()).toBe(false)

    await wrapper.get('[data-testid="mobile-webview-open-native-login"]').trigger('click')
    expect(openNativeLogin).toHaveBeenCalledTimes(1)
  })
})
