<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { Scale, SquareActivity, Trash2 } from '@lucide/vue'

import type { Schemas } from '@/types'
import type { BloodPressureCategory, BloodPressureEntry } from '@/features/health/types'

import { Button } from '@/components/ui/button'
import {
  formatBloodPressureWeight,
  formatBloodPressureWhen,
} from '@/features/health/utils/healthFormat'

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

const when = computed(() => formatBloodPressureWhen(props.entry.measuredAt, locale.value))

const tone = computed(() => {
  const tones: Record<BloodPressureCategory, { icon: string; badge: string }> = {
    low: { icon: 'text-bp-dia', badge: 'bg-bp-dia/10 text-bp-dia' },
    normal: { icon: 'text-bp-pulse', badge: 'bg-bp-pulse/10 text-bp-pulse' },
    elevated: {
      icon: 'text-bp-zone-elevated',
      badge: 'bg-bp-zone-elevated/10 text-bp-zone-elevated',
    },
    high: { icon: 'text-bp-sys', badge: 'bg-bp-sys/10 text-bp-sys' },
  }
  return tones[props.entry.category]
})

const weightLabel = computed(() =>
  props.entry.weightKg === null ? '' : formatBloodPressureWeight(props.entry.weightKg, props.units),
)

const rowLabel = computed(() => {
  const label = t('health.bloodPressure.rowLabel', {
    when: when.value.label,
    pressure: `${props.entry.systolic}/${props.entry.diastolic}`,
    category: t(`health.bloodPressure.category.${props.entry.category}`),
    pulse: props.entry.pulse,
  })
  return props.entry.arrhythmia ? `${label} ${t('health.bloodPressure.arrhythmia')}` : label
})
</script>

<template>
  <div
    class="grid w-full items-center justify-between px-3 py-1.5 hover:bg-muted/60 [grid-template-columns:repeat(5,max-content)]"
  >
    <button
      type="button"
      class="col-span-4 grid grid-cols-subgrid items-center text-start"
      :aria-label="rowLabel"
      @click="emit('edit', entry)"
    >
      <span
        class="shrink-0 text-[12px] font-medium tabular-nums"
        :class="when.sunday ? 'text-bp-sys' : 'text-muted-foreground'"
      >
        {{ when.label }}
      </span>
      <span class="inline-flex shrink-0 items-center gap-1.5">
        <SquareActivity class="size-[18px] shrink-0" :class="tone.icon" aria-hidden="true" />
        <span
          class="rounded-md px-2 py-0.5 text-center text-[15px] font-bold tabular-nums"
          :class="tone.badge"
        >
          {{ entry.systolic }}/{{ entry.diastolic }}
        </span>
      </span>
      <span class="inline-flex shrink-0 items-center gap-1">
        <svg
          v-if="entry.arrhythmia"
          viewBox="0 0 24 24"
          class="size-4 shrink-0 text-bp-arrhythmia"
          aria-hidden="true"
        >
          <path
            fill="currentColor"
            d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"
          />
          <path
            d="M4.5 12.4h3l1.4-2.6 2.2 4.8 2-3.8 1.3 1.6H19.5"
            class="fill-none stroke-white"
            stroke-width="2.4"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
        </svg>
        <svg v-else viewBox="0 0 24 24" class="size-4 shrink-0 text-bp-sys" aria-hidden="true">
          <path
            fill="currentColor"
            d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"
          />
        </svg>
        <span class="text-sm font-medium tabular-nums text-foreground">{{ entry.pulse }}</span>
      </span>
      <span v-if="weightLabel" class="inline-flex items-center gap-1">
        <Scale class="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
        <span class="text-[11px] text-muted-foreground tabular-nums">{{ weightLabel }}</span>
      </span>
      <span v-else />
    </button>
    <Button
      variant="ghost"
      size="icon"
      class="size-8 shrink-0 text-destructive"
      :aria-label="t('health.bloodPressure.delete.title')"
      @click.stop="emit('delete', entry)"
    >
      <Trash2 class="size-4" aria-hidden="true" />
    </Button>
  </div>
</template>
