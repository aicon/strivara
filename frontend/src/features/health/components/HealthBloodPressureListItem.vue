<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { Pencil, Trash2 } from '@lucide/vue'

import type { Schemas } from '@/types'
import type { BloodPressureCategory, BloodPressureEntry } from '@/features/health/types'

import { Button } from '@/components/ui/button'
import { formatWeight } from '@/features/health/utils/healthFormat'

const props = defineProps<{
  /** The reading to render. */
  entry: BloodPressureEntry
  /** The viewer's measurement system. */
  units: Schemas['Units']
}>()

const emit = defineEmits<{
  edit: [entry: BloodPressureEntry]
  delete: [entry: BloodPressureEntry]
}>()

const { t, locale } = useI18n()

const when = computed(() =>
  new Date(props.entry.measuredAt).toLocaleString(locale.value, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }),
)

const pressureClass = computed(() => {
  const tone: Record<BloodPressureCategory, string> = {
    low: 'text-brand',
    normal: 'text-foreground',
    elevated: 'text-warning',
    high: 'text-destructive',
  }
  return tone[props.entry.category]
})

const weightLabel = computed(() =>
  props.entry.weightKg === null ? '' : formatWeight(props.entry.weightKg, props.units),
)
</script>

<template>
  <div class="flex items-center gap-3 px-4 py-3">
    <div class="min-w-0 flex-1">
      <p class="text-caption text-muted-foreground">{{ when }}</p>
      <p class="text-card-heading" :class="pressureClass">
        {{ entry.systolic }}/{{ entry.diastolic }}
        <span class="text-caption font-normal text-muted-foreground">
          {{ t(`health.bloodPressure.category.${entry.category}`) }}
        </span>
      </p>
      <p class="text-caption text-muted-foreground">
        {{ entry.pulse }} bpm
        <template v-if="weightLabel"> · {{ weightLabel }}</template>
        <template v-if="entry.arrhythmia"> · {{ t('health.bloodPressure.arrhythmia') }}</template>
      </p>
    </div>
    <Button
      variant="ghost"
      size="icon"
      :aria-label="t('health.bloodPressure.form.editTitle')"
      @click="emit('edit', entry)"
    >
      <Pencil class="size-4" aria-hidden="true" />
    </Button>
    <Button
      variant="ghost"
      size="icon"
      :aria-label="t('health.bloodPressure.delete.title')"
      @click="emit('delete', entry)"
    >
      <Trash2 class="size-4" aria-hidden="true" />
    </Button>
  </div>
</template>
