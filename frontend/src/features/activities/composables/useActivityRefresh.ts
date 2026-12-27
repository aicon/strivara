import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { useToasts } from '@/composables/useToasts'
import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import { useRefreshActivitiesMutation } from '@/features/home/composables/useHome'
import type { ActivityIngestionJob } from '@/features/upload/types'

/** Shared across desktop navbar and mobile menu so the spinner and disabled state stay in sync. */
const isRefreshing = ref(false)

/**
 * Shared action for triggering a linked-provider activity sync (Strava,
 * Garmin Connect, Google Health) from any navigation entry point.
 */
export function useActivityRefresh() {
  const { t } = useI18n()
  const toasts = useToasts()
  const { data: currentUser } = useCurrentUser()
  const refreshMutation = useRefreshActivitiesMutation()

  const canRefresh = computed(
    () =>
      !!currentUser.value?.isStravaLinked ||
      !!currentUser.value?.isGarminConnectLinked ||
      !!currentUser.value?.isGoogleHealthLinked,
  )

  function showRefreshResultToast(job: ActivityIngestionJob): void {
    const created = job.activity_ids?.length ?? 0
    const skipped = job.skipped_duplicates?.length ?? 0

    if (created > 0 && skipped > 0) {
      toasts.success(t('home.refresh.successImportedWithSkipped', { created, skipped }))
      return
    }
    if (created > 0) {
      toasts.success(t('home.refresh.successImported', { created }))
      return
    }
    if (skipped > 0) {
      toasts.info(t('home.refresh.noNewWithSkipped', { skipped }))
      return
    }
    toasts.info(t('home.refresh.noNew'))
  }

  function refresh(): void {
    if (isRefreshing.value || !canRefresh.value) {
      return
    }
    isRefreshing.value = true
    refreshMutation.mutate(undefined, {
      onSuccess: (job: ActivityIngestionJob) => showRefreshResultToast(job),
      onError: () => toasts.error(t('home.refresh.error')),
      onSettled: () => {
        isRefreshing.value = false
      },
    })
  }

  return {
    canRefresh,
    isRefreshing,
    refresh,
  }
}
