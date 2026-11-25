import { ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { useToasts } from '@/composables/useToasts'
import type { DuplicateImportNotice } from '@/features/upload/components/DuplicateImportDialog.vue'
import { ACTIVITY_FILE_ACCEPT, type ActivityIngestionJob } from '@/features/upload/types'
import {
  IngestionJobFailedError,
  IngestionJobTimeoutError,
  useUploadActivityFileMutation,
} from '@/features/upload/composables/useUpload'

/** Shared so the home feed can show a placeholder while the nav picker uploads. */
const uploadPending = ref(false)

/** Whether an activity file chosen from the nav is still importing. */
export function useActivityUploadPending() {
  return uploadPending
}

/**
 * File picker for adding an activity from the navigation, not from a page card.
 *
 * @returns The hidden input binding, the click handler, and the pending flag.
 */
export function useActivityFilePicker() {
  const { t } = useI18n()
  const toasts = useToasts()
  const fileInput = ref<HTMLInputElement | null>(null)
  const duplicateNotices = ref<DuplicateImportNotice[]>([])
  const uploadMutation = useUploadActivityFileMutation()

  /** Closes the "already exists" dialog. */
  function dismissDuplicateNotice(): void {
    duplicateNotices.value = []
  }

  /** Opens the hidden file picker. */
  function pickFile(): void {
    fileInput.value?.click()
  }

  /**
   * Maps an upload failure to a user-facing message.
   *
   * @param error - The error the mutation rejected with.
   * @returns The localized message to show.
   */
  function uploadErrorMessage(error: unknown): string {
    if (error instanceof IngestionJobTimeoutError) {
      return t('home.upload.timeout')
    }
    if (error instanceof IngestionJobFailedError && error.code) {
      return t(`home.upload.failed.${error.code}`)
    }
    return t('home.upload.error')
  }

  /** Uploads the chosen file, surfacing the outcome as a toast. */
  function onFileChange(event: Event): void {
    const input = event.target as HTMLInputElement
    const file = input.files?.[0]
    input.value = ''
    if (!file) {
      return
    }
    uploadPending.value = true
    uploadMutation.mutate(file, {
      onSuccess: (job: ActivityIngestionJob) => {
        const skipped = job.skipped_duplicates ?? []
        if (skipped.length > 0) {
          duplicateNotices.value = skipped
        }
        if (job.activity_ids.length > 0) {
          toasts.success(t('home.upload.success'))
        }
      },
      onError: (error) => toasts.error(uploadErrorMessage(error)),
      onSettled: () => {
        uploadPending.value = false
      },
    })
  }

  return {
    fileInput,
    pickFile,
    onFileChange,
    acceptedFileTypes: ACTIVITY_FILE_ACCEPT,
    uploadPending,
    duplicateNotices,
    dismissDuplicateNotice,
  }
}
