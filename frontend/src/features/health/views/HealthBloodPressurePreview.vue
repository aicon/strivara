<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'

import type { BloodPressureBands, BloodPressureEntry } from '@/features/health/types'

import { Button } from '@/components/ui/button'
import { ListPanel } from '@/components/ui/list-panel'
import HealthBloodPressureChart from '@/features/health/components/HealthBloodPressureChart.vue'
import HealthBloodPressureListItem from '@/features/health/components/HealthBloodPressureListItem.vue'

/**
 * Local-only layout check for the cuff chart and list. The dev server registers
 * this route; a production build does not. Sample rows use the age-60 bands.
 */
const { t } = useI18n()
const frame = ref<'phone' | 'full'>('phone')

const bands: BloodPressureBands = {
  lowSystolic: 95,
  elevatedSystolic: 140,
  highSystolic: 150,
  lowDiastolic: 65,
  elevatedDiastolic: 90,
  highDiastolic: 95,
}

const entries: BloodPressureEntry[] = [
  reading('2026-11-10T08:00:00', 100, 100, 100, 13, 'high'),
  reading('2026-11-11T08:00:00', 99, 70, 72, 12, 'normal', false, 99.5),
  reading('2026-11-12T21:05:00', 118, 70, 100, 11, 'normal', false, null),
  reading('2026-11-13T08:10:00', 148, 82, 64, 1, 'elevated'),
  reading('2026-11-14T07:40:00', 141, 79, 61, 2, 'elevated'),
  reading('2026-11-15T18:05:00', 119, 72, 70, 3, 'normal'),
  reading('2026-11-16T09:12:00', 144, 81, 66, 4, 'elevated'),
  reading('2026-11-17T11:20:00', 128, 74, 58, 5, 'normal'),
  reading('2026-11-18T16:04:00', 151, 84, 73, 6, 'high'),
  reading('2026-11-19T14:11:00', 137, 71, 53, 7, 'normal'),
  reading('2026-11-19T17:18:00', 135, 76, 87, 8, 'normal', true),
  reading('2026-11-19T19:40:00', 154, 86, 57, 9, 'high'),
  reading('2026-11-20T08:16:00', 152, 83, 72, 10, 'high', true),
]

/** Builds one sample cuff row. */
function reading(
  measuredAt: string,
  systolic: number,
  diastolic: number,
  pulse: number,
  id: number,
  category: BloodPressureEntry['category'],
  arrhythmia = false,
  weightKg: number | null = 105.4,
): BloodPressureEntry {
  return {
    id,
    userId: 1,
    measuredAt,
    systolic,
    diastolic,
    pulse,
    weightKg,
    arrhythmia,
    source: 'omrolog',
    externalId: String(id),
    category,
  }
}

const list = [...entries].reverse()
</script>

<template>
  <section class="flex flex-col gap-3">
    <div class="flex gap-2">
      <Button
        size="sm"
        :variant="frame === 'phone' ? 'default' : 'outline'"
        :aria-pressed="frame === 'phone'"
        @click="frame = 'phone'"
      >
        360
      </Button>
      <Button
        size="sm"
        :variant="frame === 'full' ? 'default' : 'outline'"
        :aria-pressed="frame === 'full'"
        @click="frame = 'full'"
      >
        100%
      </Button>
    </div>
    <div
      class="mx-auto w-full border border-dashed border-border"
      :class="frame === 'phone' ? 'max-w-[360px]' : ''"
    >
      <div class="flex min-w-0 flex-col gap-3 px-3 py-3">
        <header class="flex flex-col gap-1">
          <h1 class="text-page-title">{{ t('health.bloodPressure.title') }}</h1>
          <p class="text-body">{{ t('health.bloodPressure.subtitle') }}</p>
        </header>
        <HealthBloodPressureChart class="w-full" :entries="entries" :bands="bands" />
        <ListPanel
          class="w-full min-w-0 max-w-[26rem]"
          :is-loading="false"
          :is-error="false"
          :is-empty="false"
          :show-header="false"
          :error-title="t('health.bloodPressure.error.title')"
          :error-description="t('health.bloodPressure.error.description')"
          :retry-label="t('health.bloodPressure.error.retry')"
        >
          <ul>
            <li v-for="entry in list" :key="entry.id" class="min-h-11">
              <HealthBloodPressureListItem class="h-full" :entry="entry" units="metric" />
            </li>
          </ul>
        </ListPanel>
      </div>
    </div>
  </section>
</template>
