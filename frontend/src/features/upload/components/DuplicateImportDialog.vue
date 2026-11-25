<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { formatZonedDateTime } from '@/utils/datetime'

/** An activity the server refused to import because one like it is already stored. */
export interface DuplicateImportNotice {
  name?: string | null
  start_time?: string | null
  timezone?: string | null
}

const props = defineProps<{
  /** Activities the import matched. Empty hides the dialog. */
  notices: DuplicateImportNotice[]
}>()

const emit = defineEmits<{
  /** The viewer closed the dialog. */
  close: []
}>()

const { t, locale } = useI18n()

const open = computed(() => props.notices.length > 0)

/**
 * The existing activity's start, in its own timezone and the viewer's language.
 *
 * @param notice - One refused import.
 * @returns The formatted date, or an empty string when the start is missing.
 */
function when(notice: DuplicateImportNotice): string {
  return formatZonedDateTime(notice.start_time, notice.timezone, locale.value, {
    dateStyle: 'medium',
    timeStyle: 'short',
  })
}

/** Closes the dialog. Overlay, Escape and the button all come through here. */
function onOpenChange(next: boolean): void {
  if (!next) {
    emit('close')
  }
}
</script>

<template>
  <Dialog :open="open" @update:open="onOpenChange">
    <DialogContent class="max-w-md" :close-label="t('home.upload.alreadyExists.close')">
      <DialogHeader>
        <DialogTitle>{{ t('home.upload.alreadyExists.title') }}</DialogTitle>
        <DialogDescription as="div" class="space-y-2">
          <p v-for="(notice, index) in notices" :key="index">
            {{
              t('home.upload.alreadyExists.body', {
                name: notice.name || '—',
                date: when(notice) || '—',
              })
            }}
          </p>
        </DialogDescription>
      </DialogHeader>
      <DialogFooter>
        <Button type="button" @click="emit('close')">
          {{ t('home.upload.alreadyExists.close') }}
        </Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
