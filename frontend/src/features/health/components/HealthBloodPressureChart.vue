<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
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
const plot = ref<SVGSVGElement | null>(null)
const hoverIndex = ref<number | null>(null)

const Y_MIN = 40
const Y_MAX = 200
const Y_TICKS = [200, 180, 160, 140, 120, 100, 80, 60, 40]
const MAX_X_LABELS = 8
const X_LABEL_SLOT = 52

const plotWidth = ref(0)
let plotObserver: ResizeObserver | null = null

/** Tracks the plot width so the date labels thin out on a narrow phone. */
function observePlot(element: SVGSVGElement | null): void {
  plotObserver?.disconnect()
  plotObserver = null
  if (!element || typeof ResizeObserver === 'undefined') {
    return
  }
  plotObserver = new ResizeObserver((entries) => {
    plotWidth.value = entries[0]?.contentRect.width ?? 0
  })
  plotObserver.observe(element)
}

onMounted(() => observePlot(plot.value))
watch(plot, observePlot)
onBeforeUnmount(() => plotObserver?.disconnect())

const maxXLabels = computed(() => {
  if (plotWidth.value <= 0) {
    return MAX_X_LABELS
  }
  return Math.max(2, Math.min(MAX_X_LABELS, Math.floor(plotWidth.value / X_LABEL_SLOT)))
})

const points = computed(() =>
  [...props.entries].sort((left, right) => left.measuredAt.localeCompare(right.measuredAt)),
)

/** Maps a mmHg value onto the 0–100 chart, with 200 at the top. */
function y(value: number): number {
  const clamped = Math.min(Y_MAX, Math.max(Y_MIN, value))
  return ((Y_MAX - clamped) / (Y_MAX - Y_MIN)) * 100
}

/** Horizontal position of one reading, in percent of the plot width. */
function xOf(index: number, count: number): number {
  if (count <= 1) {
    return 50
  }
  return (index / (count - 1)) * 100
}

/** Builds a polyline across the readings. */
function line(pick: (entry: BloodPressureEntry) => number): string {
  const rows = points.value
  if (rows.length === 0) {
    return ''
  }
  return rows.map((entry, index) => `${xOf(index, rows.length)},${y(pick(entry))}`).join(' ')
}

const systolicLine = computed(() => line((entry) => entry.systolic))
const diastolicLine = computed(() => line((entry) => entry.diastolic))
const pulseLine = computed(() => line((entry) => entry.pulse))

interface Zone {
  key: string
  y: number
  height: number
  className: string
}

/** Four systolic bands, high at the top, each filled at the OmroLog tint. */
const zones = computed((): Zone[] => {
  const edges = props.bands
  if (!edges) {
    return []
  }
  const spans = [
    { key: 'high', top: Y_MAX, bottom: edges.highSystolic, className: 'fill-bp-zone-high/10' },
    {
      key: 'elevated',
      top: edges.highSystolic,
      bottom: edges.elevatedSystolic,
      className: 'fill-bp-zone-elevated/10',
    },
    {
      key: 'normal',
      top: edges.elevatedSystolic,
      bottom: edges.lowSystolic,
      className: 'fill-bp-zone-normal/10',
    },
    { key: 'low', top: edges.lowSystolic, bottom: Y_MIN, className: 'fill-bp-zone-low/10' },
  ]
  return spans
    .filter((span) => span.top > span.bottom)
    .map((span) => ({
      key: span.key,
      y: y(span.top),
      height: y(span.bottom) - y(span.top),
      className: span.className,
    }))
})

const diaLimit = computed(() => (props.bands ? y(props.bands.highDiastolic) : null))

const bandCaption = computed(() => {
  const edges = props.bands
  if (!edges) {
    return ''
  }
  const name =
    edges.highSystolic >= 150
      ? t('health.bloodPressure.chart.bandSenior')
      : edges.highSystolic >= 140
        ? t('health.bloodPressure.chart.bandMiddle')
        : t('health.bloodPressure.chart.bandUnder40')
  return t('health.bloodPressure.chart.hint', { band: name })
})

interface XLabel {
  key: string
  label: string
  x: number
}

/** One `MM.dd` label per day, thinned so the dates do not collide. */
const xLabels = computed((): XLabel[] => {
  const rows = points.value
  const days: { index: number; key: string; label: string }[] = []
  let previous = ''
  rows.forEach((row, index) => {
    const date = new Date(row.measuredAt)
    const key = `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`
    if (key === previous) {
      return
    }
    previous = key
    days.push({
      index,
      key,
      label: `${date.getMonth() + 1}.${String(date.getDate()).padStart(2, '0')}`,
    })
  })
  const last = days.length - 1
  const limit = maxXLabels.value
  const picked =
    days.length <= limit
      ? days
      : [
          ...new Set(
            Array.from({ length: limit }, (_, step) => Math.round((step * last) / (limit - 1))),
          ),
        ]
          .sort((left, right) => left - right)
          .map((index) => days[index]!)
  const minGap = plotWidth.value > 0 ? (X_LABEL_SLOT / plotWidth.value) * 100 : 0
  const placed: XLabel[] = []
  picked.forEach((day, index) => {
    const label: XLabel = {
      key: day.key,
      label: day.label,
      x: xOf(day.index, rows.length),
    }
    const previous = placed[placed.length - 1]
    const lastLabel = index === picked.length - 1
    if (previous && label.x - previous.x < minGap) {
      if (lastLabel) {
        placed.pop()
        placed.push(label)
      }
      return
    }
    placed.push(label)
  })
  return placed
})

const hover = computed(() => {
  const index = hoverIndex.value
  const row = index === null ? undefined : points.value[index]
  if (!row || index === null) {
    return null
  }
  return {
    row,
    x: xOf(index, points.value.length),
    y: y(row.systolic),
    when: new Date(row.measuredAt).toLocaleString(locale.value, {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    }),
  }
})

/** Snaps the pointer to the nearest reading anywhere across the plot. */
function onPlotMove(event: PointerEvent): void {
  const element = plot.value
  const rows = points.value
  if (!element || rows.length === 0) {
    return
  }
  const rect = element.getBoundingClientRect()
  if (rect.width <= 0) {
    return
  }
  const ratio = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width))
  hoverIndex.value = rows.length === 1 ? 0 : Math.round(ratio * (rows.length - 1))
}
</script>

<template>
  <Card class="flex min-w-0 flex-col gap-3">
    <div class="flex flex-wrap items-center gap-2">
      <h2 class="min-w-0 text-card-heading">{{ t('health.bloodPressure.chart.title') }}</h2>
      <Button
        class="ms-auto shrink-0"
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
      <div class="flex flex-wrap items-center gap-3 text-caption">
        <span class="inline-flex items-center gap-1.5 text-bp-sys">
          <span class="inline-block h-0.5 w-4 rounded-full bg-bp-sys" />
          {{ t('health.bloodPressure.chart.sys') }}
        </span>
        <span class="inline-flex items-center gap-1.5 text-bp-dia">
          <span class="inline-block h-0.5 w-4 rounded-full bg-bp-dia" />
          {{ t('health.bloodPressure.chart.dia') }}
        </span>
        <span v-if="showPulse" class="inline-flex items-center gap-1.5 text-bp-pulse">
          <span class="inline-block h-0.5 w-4 rounded-full bg-bp-pulse" />
          {{ t('health.bloodPressure.chart.pulse') }}
        </span>
        <span class="text-hint tracking-normal normal-case">{{
          t('health.bloodPressure.chart.unit')
        }}</span>
      </div>
      <div class="grid w-full min-w-0 grid-cols-[2rem_minmax(0,1fr)] pt-3">
        <div class="relative h-64" data-axis="y">
          <span
            v-for="tick in Y_TICKS"
            :key="tick"
            class="absolute right-1 -translate-y-1/2 whitespace-nowrap text-caption tabular-nums text-muted-foreground"
            :style="{ top: `${y(tick)}%` }"
          >
            {{ tick }}
          </span>
        </div>
        <div class="relative min-w-0">
          <svg
            ref="plot"
            class="block h-64 w-full min-w-0 touch-none"
            viewBox="0 0 100 100"
            preserveAspectRatio="none"
            role="img"
            :aria-label="t('health.bloodPressure.chart.title')"
            @pointermove="onPlotMove"
            @pointerleave="hoverIndex = null"
          >
            <rect
              v-for="zone in zones"
              :key="zone.key"
              x="0"
              :y="zone.y"
              width="100"
              :height="zone.height"
              :class="zone.className"
            />
            <line
              v-for="tick in Y_TICKS"
              :key="tick"
              x1="0"
              x2="100"
              :y1="y(tick)"
              :y2="y(tick)"
              class="stroke-muted-foreground/20"
              stroke-width="1"
              vector-effect="non-scaling-stroke"
            />
            <line
              v-for="label in xLabels"
              :key="label.key"
              :x1="label.x"
              :x2="label.x"
              y1="0"
              y2="100"
              class="stroke-muted-foreground/15"
              stroke-width="1"
              vector-effect="non-scaling-stroke"
            />
            <line
              v-if="diaLimit !== null"
              x1="0"
              x2="100"
              :y1="diaLimit"
              :y2="diaLimit"
              class="stroke-bp-dia-limit"
              stroke-width="1.5"
              vector-effect="non-scaling-stroke"
            />
            <polyline
              :points="systolicLine"
              class="fill-none stroke-bp-sys"
              stroke-width="2"
              vector-effect="non-scaling-stroke"
              stroke-linejoin="round"
              stroke-linecap="round"
            />
            <polyline
              :points="diastolicLine"
              class="fill-none stroke-bp-dia"
              stroke-width="2"
              vector-effect="non-scaling-stroke"
              stroke-linejoin="round"
              stroke-linecap="round"
            />
            <polyline
              v-if="showPulse"
              :points="pulseLine"
              class="fill-none stroke-bp-pulse"
              stroke-width="2"
              vector-effect="non-scaling-stroke"
              stroke-linejoin="round"
              stroke-linecap="round"
            />
            <line
              v-if="hover"
              :x1="hover.x"
              :x2="hover.x"
              y1="0"
              y2="100"
              class="stroke-foreground/35"
              stroke-width="1"
              vector-effect="non-scaling-stroke"
            />
          </svg>
          <div
            v-if="hover"
            class="pointer-events-none absolute z-10 w-max rounded-md border bg-card px-2.5 py-1.5 text-caption shadow-md"
            :style="{
              left: `${hover.x}%`,
              top: `${hover.y}%`,
              transform:
                hover.x > 72 ? 'translate(calc(-100% - 8px), -50%)' : 'translate(8px, -50%)',
            }"
          >
            <p class="text-muted-foreground">{{ hover.when }}</p>
            <p class="text-bp-sys">
              {{ t('health.bloodPressure.chart.sys') }} {{ hover.row.systolic }}
            </p>
            <p class="text-bp-dia">
              {{ t('health.bloodPressure.chart.dia') }} {{ hover.row.diastolic }}
            </p>
            <p class="text-bp-pulse">
              {{ t('health.bloodPressure.chart.pulse') }} {{ hover.row.pulse }}
            </p>
          </div>
        </div>
        <div class="col-start-2 relative h-5 min-w-0">
          <span
            v-for="label in xLabels"
            :key="label.key"
            class="absolute text-caption tabular-nums text-muted-foreground"
            :style="{
              left: `${label.x}%`,
              transform:
                label.x < 8 ? 'none' : label.x > 92 ? 'translateX(-100%)' : 'translateX(-50%)',
            }"
          >
            {{ label.label }}
          </span>
        </div>
      </div>
      <p v-if="bandCaption" class="text-caption text-muted-foreground">{{ bandCaption }}</p>
    </template>
  </Card>
</template>
