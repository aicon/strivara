import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { VueQueryPlugin } from '@tanstack/vue-query'
import { createMemoryHistory, createRouter } from 'vue-router'

import type { GoogleHealthConfig } from '@/features/integrations/types'

import GoogleHealthCard from '@/features/integrations/components/GoogleHealthCard.vue'
import GoogleHealthConnectDialog from '@/features/integrations/components/GoogleHealthConnectDialog.vue'
import GoogleHealthCallbackView from '@/features/integrations/views/GoogleHealthCallbackView.vue'
import i18n from '@/i18n'
import PrivacyView from '@/views/PrivacyView.vue'

const fetchGoogleHealthConfigMock = vi.fn<() => Promise<GoogleHealthConfig>>()
const completeGoogleHealthLinkMock = vi.fn<(state: string, code: string) => Promise<void>>()
const retrieveGoogleHealthHealthMock = vi.fn<() => Promise<void>>().mockResolvedValue(undefined)
const updateGoogleHealthSyncSettingsMock = vi
  .fn<(input: { syncActivities: boolean; syncHealth: boolean }) => Promise<{ syncActivities: boolean; syncHealth: boolean }>>()
  .mockImplementation(async (input) => input)

vi.mock('@/features/integrations/services/googleHealth', () => ({
  fetchGoogleHealthConfig: () => fetchGoogleHealthConfigMock(),
  setGoogleHealthClient: vi.fn<() => Promise<void>>().mockResolvedValue(undefined),
  updateGoogleHealthSyncSettings: (input: { syncActivities: boolean; syncHealth: boolean }) =>
    updateGoogleHealthSyncSettingsMock(input),
  authorizeGoogleHealth: vi
    .fn<() => Promise<{ authorizationUrl: string; state: string }>>()
    .mockResolvedValue({ authorizationUrl: 'https://accounts.google.com/o/oauth2/v2/auth', state: 'st' }),
  completeGoogleHealthLink: (state: string, code: string) =>
    completeGoogleHealthLinkMock(state, code),
  retrieveGoogleHealthActivities: vi.fn<() => Promise<void>>().mockResolvedValue(undefined),
  retrieveGoogleHealthHealth: (...args: unknown[]) =>
    (retrieveGoogleHealthHealthMock as (...a: unknown[]) => Promise<void>)(...args),
  unlinkGoogleHealth: vi.fn<() => Promise<void>>().mockResolvedValue(undefined),
}))

const passthrough = { template: '<div><slot /></div>' }

function mountConnectDialog() {
  return mount(GoogleHealthConnectDialog, {
    props: { open: false, pending: false },
    global: {
      plugins: [i18n],
      stubs: {
        Dialog: passthrough,
        DialogContent: passthrough,
        DialogHeader: passthrough,
        DialogTitle: passthrough,
        DialogDescription: passthrough,
        DialogFooter: passthrough,
      },
    },
  })
}

describe('GoogleHealthConnectDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('displays redirect URI and emits per-user credentials when both fields are filled', async () => {
    fetchGoogleHealthConfigMock.mockResolvedValue({
      hasServerClient: false,
      hasUserClient: false,
      redirectUri: 'https://strivara.example.com/google-health/callback',
      scopes: [],
    })
    const wrapper = mountConnectDialog()
    await wrapper.setProps({ open: true })
    await flushPromises()

    const uriInput = wrapper.find<HTMLInputElement>('#google-health-redirect-uri')
    expect(uriInput.element.value).toBe('https://strivara.example.com/google-health/callback')

    await wrapper.find('#google-health-client-id').setValue('my-client.apps.googleusercontent.com')
    await wrapper.find('#google-health-client-secret').setValue('my-secret')
    await wrapper.find('form').trigger('submit')

    expect(wrapper.emitted('submit')).toEqual([
      [{ clientId: 'my-client.apps.googleusercontent.com', clientSecret: 'my-secret' }],
    ])
  })

  it('allows submitting with blank fields when server fallback client is configured', async () => {
    fetchGoogleHealthConfigMock.mockResolvedValue({
      hasServerClient: true,
      hasUserClient: false,
      redirectUri: 'https://strivara.example.com/google-health/callback',
      scopes: [],
    })
    const wrapper = mountConnectDialog()
    await wrapper.setProps({ open: true })
    await flushPromises()

    await wrapper.find('form').trigger('submit')

    expect(wrapper.emitted('submit')).toEqual([[null]])
  })

  it('allows submitting with blank fields when per-user client is already saved', async () => {
    fetchGoogleHealthConfigMock.mockResolvedValue({
      hasServerClient: false,
      hasUserClient: true,
      redirectUri: 'https://strivara.example.com/google-health/callback',
      scopes: [],
    })
    const wrapper = mountConnectDialog()
    await wrapper.setProps({ open: true })
    await flushPromises()

    await wrapper.find('form').trigger('submit')

    expect(wrapper.emitted('submit')).toEqual([[null]])
  })

  it('blocks submit when only client ID is filled', async () => {
    fetchGoogleHealthConfigMock.mockResolvedValue({
      hasServerClient: true,
      hasUserClient: true,
      redirectUri: 'https://strivara.example.com/google-health/callback',
      scopes: [],
    })
    const wrapper = mountConnectDialog()
    await wrapper.setProps({ open: true })
    await flushPromises()

    await wrapper.find('#google-health-client-id').setValue('only-id')
    await wrapper.find('form').trigger('submit')

    expect(wrapper.emitted('submit')).toBeUndefined()
  })
})

describe('GoogleHealthCard', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('shows Connect button when unlinked and Connected badge when linked', () => {
    const unlinked = mount(GoogleHealthCard, {
      props: { linked: false },
      global: { plugins: [i18n, VueQueryPlugin] },
    })
    expect(unlinked.text()).toContain('Google Health')
    expect(unlinked.text()).toContain('Connect')
    expect(unlinked.text()).not.toContain('Connected')

    const linked = mount(GoogleHealthCard, {
      props: { linked: true, missingSleepScope: false, missingScopes: [] },
      global: { plugins: [i18n, VueQueryPlugin] },
    })
    expect(linked.text()).toContain('Connected')
    expect(linked.text()).toContain('Options')
    expect(linked.text()).not.toContain('Permissions incomplete')
  })

  it('shows missing scopes badge, sleep label and reconnect CTA when legacy missingSleepScope is true', () => {
    const wrapper = mount(GoogleHealthCard, {
      props: { linked: true, missingSleepScope: true },
      global: { plugins: [i18n, VueQueryPlugin] },
    })
    expect(wrapper.text()).toContain('Permissions incomplete')
    expect(wrapper.text()).toContain('Missing access for: sleep')
    expect(wrapper.text()).toContain('Reconnect')
  })

  it('lists all missing scope areas and opens connect dialog on Reconnect click', async () => {
    const wrapper = mount(GoogleHealthCard, {
      props: { linked: true, missingScopes: ['location', 'sleep'] },
      global: {
        plugins: [i18n, VueQueryPlugin],
        stubs: {
          GoogleHealthConnectDialog: {
            name: 'GoogleHealthConnectDialog',
            props: ['open', 'pending'],
            template: '<div class="connect-dialog-stub" :data-open="String(open)" />',
          },
        },
      },
    })
    expect(wrapper.text()).toContain('Permissions incomplete')
    expect(wrapper.text()).toContain('Missing access for: GPS map, sleep')

    const reconnectBtn = wrapper
      .findAll('button')
      .find((btn) => btn.text().trim() === 'Reconnect')
    expect(reconnectBtn).toBeDefined()
    await reconnectBtn!.trigger('click')
    expect(wrapper.find('.connect-dialog-stub').attributes('data-open')).toBe('true')
  })

  it('submits health retrieve range via retrieveGoogleHealthHealth', async () => {
    const wrapper = mount(GoogleHealthCard, {
      props: { linked: true, missingSleepScope: false },
      global: {
        plugins: [i18n, VueQueryPlugin],
        stubs: {
          RetrieveRangeDialog: {
            name: 'RetrieveRangeDialog',
            props: ['title', 'open', 'pending'],
            emits: ['submit', 'update:open'],
            template:
              '<button class="stub-submit" :data-title="title" @click="$emit(\'submit\', { startDate: \'2026-04-01\', endDate: \'2026-04-10\' })" />',
          },
        },
      },
    })
    const healthDialogBtn = wrapper.find('[data-title="Retrieve Google Health health data"]')
    expect(healthDialogBtn.exists()).toBe(true)
    await healthDialogBtn.trigger('click')
    await flushPromises()
    expect(retrieveGoogleHealthHealthMock).toHaveBeenCalledWith({
      startDate: '2026-04-01',
      endDate: '2026-04-10',
    })
  })

  it('displays active auto-sync summary and saves updated sync settings', async () => {
    fetchGoogleHealthConfigMock.mockResolvedValue({
      hasServerClient: true,
      hasUserClient: false,
      redirectUri: 'https://strivara.example.com/google-health/callback',
      scopes: [],
      syncActivities: true,
      syncHealth: false,
    })
    const wrapper = mount(GoogleHealthCard, {
      props: { linked: true },
      global: {
        plugins: [i18n, VueQueryPlugin],
        stubs: {
          GoogleHealthSyncSettingsDialog: {
            name: 'GoogleHealthSyncSettingsDialog',
            props: ['open', 'syncActivities', 'syncHealth', 'pending'],
            emits: ['submit', 'update:open'],
            template:
              '<button class="sync-save-stub" @click="$emit(\'submit\', { syncActivities: false, syncHealth: false })" />',
          },
        },
      },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('Activities')
    expect(wrapper.text()).not.toContain('· Activities')

    await wrapper.find('.sync-save-stub').trigger('click')
    await flushPromises()
    expect(updateGoogleHealthSyncSettingsMock).toHaveBeenCalledWith({
      syncActivities: false,
      syncHealth: false,
    })
    expect(wrapper.text()).toContain('Auto-sync off')
    expect(wrapper.text()).not.toContain('· Auto-sync off')
  })

  it('hides auto-sync indicator when fetchGoogleHealthConfig fails', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    fetchGoogleHealthConfigMock.mockRejectedValue(new Error('network error'))
    const wrapper = mount(GoogleHealthCard, {
      props: { linked: true },
      global: { plugins: [i18n, VueQueryPlugin] },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('Connected')
    expect(wrapper.text()).not.toContain('Activities')
    expect(wrapper.text()).not.toContain('Health data')
    expect(errorSpy).toHaveBeenCalled()
    errorSpy.mockRestore()
  })
})

describe('GoogleHealthCallbackView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('exchanges state and code then redirects to settings-integrations', async () => {
    completeGoogleHealthLinkMock.mockResolvedValue(undefined)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/google-health/callback', name: 'google-health-callback', component: GoogleHealthCallbackView },
        { path: '/settings/integrations', name: 'settings-integrations', component: { template: '<div />' } },
      ],
    })
    await router.push('/google-health/callback?state=st-123&code=cd-456')
    await router.isReady()

    mount(GoogleHealthCallbackView, {
      global: { plugins: [i18n, VueQueryPlugin, router] },
    })
    await flushPromises()

    expect(completeGoogleHealthLinkMock).toHaveBeenCalledWith('st-123', 'cd-456')
    expect(router.currentRoute.value.name).toBe('settings-integrations')
  })

  it('redirects without calling link when OAuth returns an error query param', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/google-health/callback', name: 'google-health-callback', component: GoogleHealthCallbackView },
        { path: '/settings/integrations', name: 'settings-integrations', component: { template: '<div />' } },
      ],
    })
    await router.push('/google-health/callback?error=access_denied')
    await router.isReady()

    mount(GoogleHealthCallbackView, {
      global: { plugins: [i18n, VueQueryPlugin, router] },
    })
    await flushPromises()

    expect(completeGoogleHealthLinkMock).not.toHaveBeenCalled()
    expect(router.currentRoute.value.name).toBe('settings-integrations')
  })
})

describe('PrivacyView', () => {
  it('renders self-hosted privacy policy with Health Connect, GPS/BLE, Limited Use, and deletion disclosures', () => {
    const wrapper = mount(PrivacyView, {
      global: { plugins: [i18n, VueQueryPlugin] },
    })
    expect(wrapper.text()).toContain('Strivara Privacy Policy')
    expect(wrapper.text()).toContain('Android Health Connect')
    expect(wrapper.text()).toContain('Bluetooth Low Energy (BLE)')
    expect(wrapper.text()).toContain('Limited Use')
    expect(wrapper.text()).toContain('Full account & data deletion')
  })
})
