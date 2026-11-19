<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import type { BloodPressureBands, BloodPressureEntry } from '@/features/health/types'

import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'

const props = defineProps<{
  /** Readings in any order; the chart sorts them oldest first. */
  entries: BloodPressureEntry[]
  /** Age-band edges, or null while the series is still loading. */
  bands: BloodPressureBands | null
}>()

const { t, locale } = useI18n()
const showPulse = ref(false)

const Y_MIN = 40
const Y_MAX = 200

const points = computed(() =>
  [...props.entries].sort((left, right) => left.measuredAt.localeCompare(right.measuredAt)),
)

/** Maps a mmHg value onto the 0–100 chart, with 200 at the top. */
function y(value: number): number {
  const clamped = Math.min(Y_MAX, Math.max(Y_MIN, value))
  return ((Y_MAX - clamped) / (Y_MAX - Y_MIN)) * 100
}

/** Builds a polyline across the readings. */
function line(pick: (entry: BloodPressureEntry) => number): string {
  const rows = points.value
  if (rows.length === 0) {
    return ''
  }
  return rows
    .map((entry, index) => {
      const x = rows.length === 1 ? 50 : (index / (rows.length - 1)) * 100
      return `${x},${y(pick(entry))}`
    })
    .join(' ')
}

const systolicLine = computed(() => line((entry) => entry.systolic))
const diastolicLine = computed(() => line((entry) => entry.diastolic))
const pulseLine = computed(() => line((entry) => entry.pulse))

const rangeLabel = computed(() => {
  const rows = points.value
  const first = rows[0]
  const last = rows[rows.length - 1]
  if (!first || !last) {
    return ''
  }
  const format = (iso: string) =>
    new Date(iso).toLocaleString(locale.value, {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    })
  if (first === last) {
    return format(first.measuredAt)
  }
  return `${format(first.measuredAt)} – ${format(last.measuredAt)}`
})
</script>

<template>
  <Card class="flex min-w-0 flex-col gap-3">
    <div class="flex flex-wrap items-center gap-2">
      <h2 class="text-card-heading">{{ t('health.bloodPressure.chart.title') }}</h2>
      <Button
        class="ms-auto"
        size="sm"
        :variant="showPulse ? 'default' : 'outline'"
        :aria-pressed="showPulse"
        @click="showPulse = !showPulse"
      >
        {{ t('health.bloodPressure.pulseToggle') }}
      </Button>
    </div>
    <p v-if="points.length === 0" class="text-body">{{ t('health.bloodPressure.chart.empty') }}</p>
    <template v-else>
      <svg
        class="h-64 w-full"
        viewBox="0 0 100 100"
        preserveAspectRatio="none"
        role="img"
        :aria-label="t('health.bloodPressure.chart.title')"
      >
        <template v-if="bands">
          <rect
            x="0"
            :y="y(Y_MAX)"
            width="100"
            :height="y(bands.highSystolic) - y(Y_MAX)"
            class="fill-destructive/15"
          />
          <rect
            x="0"
            :y="y(bands.highSystolic)"
            width="100"
            :height="y(bands.elevatedSystolic) - y(bands.highSystolic)"
            class="fill-warning/20"
          />
          <rect
            x="0"
            :y="y(bands.elevatedSystolic)"
            width="100"
            :height="y(bands.lowSystolic) - y(bands.elevatedSystolic)"
            class="fill-brand/10"
          />
          <rect
            x="0"
            :y="y(bands.lowSystolic)"
            width="100"
            :height="y(Y_MIN) - y(bands.lowSystolic)"
            class="fill-brand/25"
          />
        </template>
        <polyline
          :points="systolicLine"
          class="fill-none stroke-destructive"
          stroke-width="2"
          vector-effect="non-scaling-stroke"
          stroke-linejoin="round"
        />
        <polyline
          :points="diastolicLine"
          class="fill-none stroke-brand"
          stroke-width="2"
          vector-effect="non-scaling-stroke"
          stroke-linejoin="round"
        />
        <polyline
          v-if="showPulse"
          :points="pulseLine"
          class="fill-none stroke-warning"
          stroke-width="1.5"
          stroke-dasharray="4 3"
          vector-effect="non-scaling-stroke"
        />
      </svg>
      <div class="flex flex-wrap gap-3 text-caption text-muted-foreground">
        <span class="text-destructive">{{ t('health.bloodPressure.chart.systolic') }}</span>
        <span class="text-brand">{{ t('health.bloodPressure.chart.diastolic') }}</span>
        <span v-if="showPulse" class="text-warning">{{
          t('health.bloodPressure.chart.pulse')
        }}</span>
        <span class="ms-auto">{{ rangeLabel }}</span>
      </div>
    </template>
  </Card>
</template>
