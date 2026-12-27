import { ref } from 'vue'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'

import type { User } from '@/features/auth/types'

import HomeView from '@/features/home/views/HomeView.vue'
import i18n from '@/i18n'

const currentUser = ref<Partial<User> | null>(null)

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: currentUser }),
}))
vi.mock('@/features/activities/composables/useActivityDetail', () => ({
  useDisplayUnits: () => ref('metric'),
}))
vi.mock('@/features/upload/composables/useActivityFilePicker', () => ({
  useActivityUploadPending: () => ref(false),
}))
vi.mock('@/composables/useInfiniteScroll', () => ({ useInfiniteScroll: vi.fn<() => void>() }))

function query<T>(data: T) {
  return {
    data: ref(data),
    isPending: ref(false),
    isError: ref(false),
    isLoading: ref(false),
    hasNextPage: ref(false),
    isFetchingNextPage: ref(false),
    fetchNextPage: vi.fn<() => void>(),
    refetch: vi.fn<() => void>(),
  }
}

vi.mock('@/features/home/composables/useHome', () => ({
  appendFeedPages: () => [],
  loadNextFeedPage: vi.fn<() => void>(),
  useActivityStatsQuery: () => query(undefined),
  useGoalResultsQuery: () => query([]),
  useUserActivitiesFeed: () => query({ pages: [[]] }),
  useFollowersActivitiesFeed: () => query({ pages: [] }),
  useRefreshActivitiesMutation: () => ({ isPending: ref(false), mutate: vi.fn<() => void>() }),
}))

const stub = { template: '<div />' }

beforeAll(() => {
  window.matchMedia = vi.fn<() => unknown>().mockImplementation(() => ({
    matches: false,
    addEventListener: vi.fn<() => void>(),
    removeEventListener: vi.fn<() => void>(),
  })) as unknown as typeof window.matchMedia
})

function mountHome(user: Partial<User>) {
  currentUser.value = {
    id: 1,
    name: 'A',
    username: 'a',
    isStravaLinked: false,
    isGarminConnectLinked: false,
    isGoogleHealthLinked: false,
    ...user,
  }
  return mount(HomeView, {
    global: {
      plugins: [i18n],
      stubs: {
        HomeActivityCalendar: stub,
        HomeProfileCard: stub,
        UserDistanceStats: { template: '<div data-testid="distance-stats" />' },
        UserGoalResults: stub,
        HomeActivityCard: stub,
        HomeActivityCardSkeleton: stub,
        EmptyState: stub,
      },
    },
  })
}

describe('HomeView quick refresh button', () => {
  it('is hidden when no integration is linked', () => {
    expect(mountHome({}).text()).not.toContain(i18n.global.t('home.refresh.label'))
  })

  it.each([
    ['Strava', { isStravaLinked: true }],
    ['Garmin', { isGarminConnectLinked: true }],
    ['Google Health', { isGoogleHealthLinked: true }],
  ])('is shown when only %s is linked', (_name, user) => {
    expect(mountHome(user).text()).toContain(i18n.global.t('home.refresh.label'))
  })

  it('is rendered below the distance stats card', () => {
    const html = mountHome({ isStravaLinked: true }).html()
    const statsIndex = html.indexOf('data-testid="distance-stats"')
    const refreshIndex = html.indexOf(i18n.global.t('home.refresh.label'))
    expect(statsIndex).toBeGreaterThan(-1)
    expect(refreshIndex).toBeGreaterThan(statsIndex)
  })
})
