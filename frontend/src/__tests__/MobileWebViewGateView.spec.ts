import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { createI18n } from 'vue-i18n'

import MobileWebViewGateView from '@/features/auth/views/MobileWebViewGateView.vue'
import { openNativeLogin } from '@/features/auth/services/mobileBridge'

vi.mock('@/features/auth/services/mobileBridge', () => ({
  openNativeLogin: vi.fn().mockResolvedValue(undefined),
}))

vi.mock('@/features/config/composables/useAppConfig', () => ({
  useAppConfig: () => ({
    config: { branding: { appName: 'Strivara' } },
  }),
}))

vi.mock('@/composables/useTelemetry', () => ({
  useTelemetry: () => ({ captureError: vi.fn(), trackEvent: vi.fn() }),
}))

describe('MobileWebViewGateView', () => {
  afterEach(() => {
    vi.clearAllMocks()
  })

  it('renders without a password field and opens native login', async () => {
    const i18n = createI18n({
      legacy: false,
      locale: 'en',
      messages: {
        en: {
          login: {
            mobileGate: {
              subtitle: 'Continue in the Strivara app to sign in',
              continueButton: 'Sign in with the app',
              hint: 'No password here',
            },
          },
        },
      },
    })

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
