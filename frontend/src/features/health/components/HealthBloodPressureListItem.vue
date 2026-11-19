<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { Heart, HeartCrack, HeartPulse, Scale, Trash2 } from '@lucide/vue'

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
  <div class="flex items-center gap-1 px-2 py-1.5">
    <button
      type="button"
      class="flex min-w-0 flex-1 items-center gap-1.5 rounded-md px-1 py-1 text-start hover:bg-muted/60"
      :aria-label="rowLabel"
      @click="emit('edit', entry)"
    >
      <span
        class="w-[6.75rem] shrink-0 text-[12px] font-medium tabular-nums"
        :class="when.sunday ? 'text-bp-sys' : 'text-muted-foreground'"
      >
        {{ when.label }}
      </span>
      <HeartPulse class="size-4 shrink-0" :class="tone.icon" aria-hidden="true" />
      <span
        class="shrink-0 rounded-md px-2 py-0.5 text-center text-[15px] font-bold tabular-nums"
        :class="tone.badge"
      >
        {{ entry.systolic }}/{{ entry.diastolic }}
      </span>
      <HeartCrack
        v-if="entry.arrhythmia"
        class="size-3.5 shrink-0 text-bp-arrhythmia"
        aria-hidden="true"
      />
      <Heart v-else class="size-3.5 shrink-0 text-bp-sys" aria-hidden="true" />
      <span class="shrink-0 text-sm font-medium tabular-nums text-foreground">{{
        entry.pulse
      }}</span>
      <template v-if="weightLabel">
        <Scale class="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
        <span class="truncate text-[11px] text-muted-foreground tabular-nums">{{
          weightLabel
        }}</span>
      </template>
    </button>
    <Button
      variant="ghost"
      size="icon"
      class="size-8 shrink-0 text-destructive"
      :aria-label="t('health.bloodPressure.delete.title')"
      @click="emit('delete', entry)"
    >
      <Trash2 class="size-4" aria-hidden="true" />
    </Button>
  </div>
</template>
