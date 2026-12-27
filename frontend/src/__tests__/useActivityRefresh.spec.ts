import { ref } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'

import type { User } from '@/features/auth/types'
import type { ActivityIngestionJob } from '@/features/upload/types'

import { useActivityRefresh } from '@/features/activities/composables/useActivityRefresh'
import i18n from '@/i18n'

const currentUser = ref<Partial<User> | null>(null)
const toastSuccess = vi.fn<(msg: string) => void>()
const toastInfo = vi.fn<(msg: string) => void>()
const toastError = vi.fn<(msg: string) => void>()
interface MutateCallbacks {
  onSuccess: (job: ActivityIngestionJob) => void
  onError: (err: Error) => void
  onSettled: () => void
}
const mutateMock = vi.fn<(vars: undefined, callbacks: MutateCallbacks) => void>()

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: currentUser }),
}))
vi.mock('@/composables/useToasts', () => ({
  useToasts: () => ({
    success: toastSuccess,
    info: toastInfo,
    error: toastError,
  }),
}))
vi.mock('@/features/home/composables/useHome', () => ({
  useRefreshActivitiesMutation: () => ({ mutate: mutateMock }),
}))

function mountComposable() {
  let api!: ReturnType<typeof useActivityRefresh>
  mount(
    {
      setup() {
        api = useActivityRefresh()
        return () => null
      },
    },
    { global: { plugins: [i18n] } },
  )
  return api
}

function makeJob(activityIds: number[], skippedCount: number): ActivityIngestionJob {
  return {
    id: 'job-1',
    kind: 'refresh',
    status: 'completed',
    activity_ids: activityIds,
    skipped_duplicates: Array.from({ length: skippedCount }, (_, i) => ({
      name: `Dup ${i + 1}`,
      start_time: '2026-12-26T08:00:00Z',
      timezone: 'UTC',
    })),
    created_at: '2026-12-26T08:00:00Z',
    updated_at: '2026-12-26T08:01:00Z',
  }
}

describe('useActivityRefresh', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    currentUser.value = {
      id: 1,
      isStravaLinked: false,
      isGarminConnectLinked: false,
      isGoogleHealthLinked: true,
    }
  })

  it('shows success toast when only new activities are synced', () => {
    const api = mountComposable()
    api.refresh()
    const callbacks = mutateMock.mock.calls[0]![1]
    callbacks.onSuccess(makeJob([1, 2], 0))
    callbacks.onSettled()
    expect(toastSuccess).toHaveBeenCalledWith(
      i18n.global.t('home.refresh.successImported', { created: 2 }),
    )
  })

  it('shows success toast with skipped count when both created and skipped exist', () => {
    const api = mountComposable()
    api.refresh()
    const callbacks = mutateMock.mock.calls[0]![1]
    callbacks.onSuccess(makeJob([1, 2, 3], 2))
    callbacks.onSettled()
    expect(toastSuccess).toHaveBeenCalledWith(
      i18n.global.t('home.refresh.successImportedWithSkipped', { created: 3, skipped: 2 }),
    )
  })

  it('shows info toast with skipped count when 0 created and >0 skipped', () => {
    const api = mountComposable()
    api.refresh()
    const callbacks = mutateMock.mock.calls[0]![1]
    callbacks.onSuccess(makeJob([], 4))
    callbacks.onSettled()
    expect(toastInfo).toHaveBeenCalledWith(
      i18n.global.t('home.refresh.noNewWithSkipped', { skipped: 4 }),
    )
  })

  it('shows info toast when 0 created and 0 skipped', () => {
    const api = mountComposable()
    api.refresh()
    const callbacks = mutateMock.mock.calls[0]![1]
    callbacks.onSuccess(makeJob([], 0))
    callbacks.onSettled()
    expect(toastInfo).toHaveBeenCalledWith(i18n.global.t('home.refresh.noNew'))
  })

  it('shows error toast when mutation fails', () => {
    const api = mountComposable()
    api.refresh()
    const callbacks = mutateMock.mock.calls[0]![1]
    callbacks.onError(new Error('boom'))
    callbacks.onSettled()
    expect(toastError).toHaveBeenCalledWith(i18n.global.t('home.refresh.error'))
  })
})
