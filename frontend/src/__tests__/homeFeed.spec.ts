import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { Activity } from '@/features/activities/types'

import { fetchUserActivities } from '@/features/activities/services/activities'
import { useAuthStore } from '@/features/auth/stores/auth'
import {
  appendFeedPages,
  loadNextFeedPage,
  useUserActivitiesFeed,
} from '@/features/home/composables/useHome'

vi.mock('@/features/activities/services/activities', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activities/services/activities')>()),
  fetchUserActivities: vi.fn<(page: number, numRecords: number) => Promise<Activity[]>>(),
}))

function rows(start: number, count: number): Activity[] {
  return Array.from({ length: count }, (_, index) => ({ id: start + index }) as Activity)
}

let wrapper: ReturnType<typeof mount> | undefined

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.clearAllMocks()
})

function mountFeed(): ReturnType<typeof useUserActivitiesFeed> {
  const pinia = createPinia()
  setActivePinia(pinia)
  useAuthStore(pinia).isAuthenticated = true
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  let feed: ReturnType<typeof useUserActivitiesFeed> | undefined
  const TestComponent = defineComponent({
    setup() {
      feed = useUserActivitiesFeed(1)
      return () => h('div')
    },
  })
  wrapper = mount(TestComponent, {
    global: { plugins: [pinia, [VueQueryPlugin, { queryClient }]] },
  })
  if (!feed) {
    throw new Error('Home feed was not initialized')
  }
  return feed
}

describe('home activity feed', () => {
  it('keeps the first copy of an activity when a later page repeats it', () => {
    const combined = appendFeedPages([
      [{ id: 3 }, { id: 2 }],
      [{ id: 2 }, { id: 1 }],
    ])
    expect(combined.map((item) => item.id)).toEqual([3, 2, 1])
  })

  it('requests 10 activities and does not ask for the next page until asked', async () => {
    vi.mocked(fetchUserActivities).mockImplementation(async (page: number) =>
      page === 1 ? rows(1, 10) : rows(11, 4),
    )
    const feed = mountFeed()
    await flushPromises()

    expect(fetchUserActivities).toHaveBeenCalledTimes(1)
    expect(fetchUserActivities).toHaveBeenCalledWith(1, 10, expect.any(AbortSignal))

    await feed.fetchNextPage()
    await flushPromises()

    expect(fetchUserActivities).toHaveBeenCalledTimes(2)
    expect(fetchUserActivities).toHaveBeenLastCalledWith(2, 10, expect.any(AbortSignal))
    expect(feed.hasNextPage.value).toBe(false)
  })

  it('does not start another page while the previous one is still loading', async () => {
    const loading = { current: false }
    let calls = 0
    let release: (() => void) | undefined
    const load = () =>
      new Promise<void>((resolve) => {
        calls += 1
        release = resolve
      })

    loadNextFeedPage(loading, true, load)
    loadNextFeedPage(loading, true, load)
    expect(calls).toBe(1)

    release?.()
    await flushPromises()
    loadNextFeedPage(loading, true, load)
    expect(calls).toBe(2)
  })
})
