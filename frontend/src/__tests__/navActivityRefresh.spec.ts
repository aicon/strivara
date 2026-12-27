import { computed, ref } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import AppNavbar from '@/components/layout/AppNavbar.vue'
import MenuMobileView from '@/views/MenuMobileView.vue'
import { useAuthStore } from '@/features/auth/stores/auth'
import i18n from '@/i18n'

const canRefresh = ref(false)
const isRefreshing = ref(false)
const refreshMock = vi.fn<() => void>()

vi.mock('vue-router', () => ({
  RouterLink: { props: ['to'], template: '<a><slot /></a>' },
  useRoute: () => ({ name: 'home' }),
  useRouter: () => ({ push: vi.fn<() => void>() }),
}))
vi.mock('@/features/config/composables/useAppConfig', () => ({
  useAppConfig: () => ({ config: ref({ branding: { appName: 'Strivara' } }) }),
}))
vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref({ id: 1, name: 'Test User', avatarUrl: null }) }),
}))
vi.mock('@/features/core/composables/useUpdateCheck', () => ({
  useUpdateCheck: () => ({ updateAvailable: ref(false), latestVersion: ref(null) }),
}))
vi.mock('@/features/upload/composables/useActivityFilePicker', () => ({
  useActivityFilePicker: () => ({
    fileInput: ref(null),
    pickFile: vi.fn<() => void>(),
    onFileChange: vi.fn<() => void>(),
    acceptedFileTypes: '.gpx,.tcx,.fit,.gz',
    duplicateNotices: ref([]),
    dismissDuplicateNotice: vi.fn<() => void>(),
  }),
}))
vi.mock('@/features/activities/composables/useActivityRefresh', () => ({
  useActivityRefresh: () => ({
    canRefresh: computed(() => canRefresh.value),
    isRefreshing,
    refresh: refreshMock,
  }),
}))

const passthrough = { template: '<div><slot /></div>' }

describe('Navigation sync activities action', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    const auth = useAuthStore()
    auth.isAuthenticated = true
    canRefresh.value = false
    isRefreshing.value = false
    vi.clearAllMocks()
  })

  it('AppNavbar hides sync item when no provider is linked', () => {
    const wrapper = mount(AppNavbar, {
      global: {
        plugins: [i18n],
        stubs: {
          LocaleSwitcher: true,
          ThemeToggle: true,
          AppLogo: true,
          UserAvatar: true,
          NotificationsMenu: true,
          DuplicateImportDialog: true,
          DropdownMenu: passthrough,
          DropdownMenuTrigger: passthrough,
          DropdownMenuContent: passthrough,
          DropdownMenuItem: {
            props: ['disabled'],
            emits: ['select'],
            template: '<button :disabled="disabled" @click="$emit(\'select\')"><slot /></button>',
          },
          DropdownMenuSeparator: true,
          Badge: true,
        },
      },
    })
    expect(wrapper.text()).not.toContain(i18n.global.t('home.refresh.label'))
    wrapper.unmount()
  })

  it('AppNavbar renders sync right after add-activity when canRefresh and calls refresh', async () => {
    canRefresh.value = true
    const wrapper = mount(AppNavbar, {
      global: {
        plugins: [i18n],
        stubs: {
          LocaleSwitcher: true,
          ThemeToggle: true,
          AppLogo: true,
          UserAvatar: true,
          NotificationsMenu: true,
          DuplicateImportDialog: true,
          DropdownMenu: passthrough,
          DropdownMenuTrigger: passthrough,
          DropdownMenuContent: passthrough,
          DropdownMenuItem: {
            props: ['disabled'],
            emits: ['select'],
            template: '<button :disabled="disabled" @click="$emit(\'select\')"><slot /></button>',
          },
          DropdownMenuSeparator: true,
          Badge: true,
        },
      },
    })
    const html = wrapper.html()
    const addIdx = html.indexOf(i18n.global.t('home.addActivity'))
    const syncIdx = html.indexOf(i18n.global.t('home.refresh.label'))
    expect(addIdx).toBeGreaterThan(-1)
    expect(syncIdx).toBeGreaterThan(addIdx)

    const syncButton = wrapper
      .findAll('button')
      .find((b) => b.text().includes(i18n.global.t('home.refresh.label')))
    await syncButton!.trigger('click')
    expect(refreshMock).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('MenuMobileView toggles sync button based on canRefresh and calls refresh', async () => {
    const stubs = {
      LocaleSwitcher: true,
      ThemeToggle: true,
      AppFooter: true,
      DuplicateImportDialog: true,
      Badge: true,
      Card: passthrough,
      Button: { template: '<button><slot /></button>' },
    }
    const hidden = mount(MenuMobileView, { global: { plugins: [i18n], stubs } })
    expect(hidden.text()).not.toContain(i18n.global.t('home.refresh.label'))

    canRefresh.value = true
    const shown = mount(MenuMobileView, { global: { plugins: [i18n], stubs } })
    const btn = shown
      .findAll('button')
      .find((b) => b.text().includes(i18n.global.t('home.refresh.label')))
    expect(btn).toBeTruthy()
    await btn!.trigger('click')
    expect(refreshMock).toHaveBeenCalledTimes(1)
  })
})
