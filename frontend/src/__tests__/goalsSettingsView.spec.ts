import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { createPinia, setActivePinia } from 'pinia'
import GoalsSettingsView from '@/features/goals/views/GoalsSettingsView.vue'
import i18n from '@/i18n'
import { createRouter, createMemoryHistory } from 'vue-router'
import { useAuthStore } from '@/features/auth/stores/auth'

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: { value: { units: 'metric', id: 1 } } }),
}))

vi.mock('@/features/goals/services/goals', async () => {
  const actual = await vi.importActual<typeof import('@/features/goals/services/goals')>(
    '@/features/goals/services/goals',
  )
  return {
    ...actual,
    fetchGoals: vi.fn<() => Promise<unknown[]>>(async () => [
      actual.mapGoal({
        id: 1,
        user_id: 1,
        interval: 'daily',
        activity_type: 'walk',
        goal_type: 'distance',
        goal_distance: 1000,
      }),
      actual.mapGoal({
        id: 2,
        user_id: 1,
        interval: 'daily',
        activity_type: 'foot',
        goal_type: 'steps',
        goal_steps: 4000,
      }),
    ]),
  }
})

describe('GoalsSettingsView', () => {
  it('renders walk distance and foot steps goals', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const pinia = createPinia()
    setActivePinia(pinia)
    useAuthStore(pinia).isAuthenticated = true
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: GoalsSettingsView }],
    })
    await router.push('/')
    await router.isReady()
    const wrapper = mount(GoalsSettingsView, {
      global: {
        plugins: [i18n, router, pinia, [VueQueryPlugin, { queryClient: client }]],
      },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('4000')
    expect(wrapper.text()).toMatch(/Walk|Gyaloglás|Steps|Lépések/)
  })
})
