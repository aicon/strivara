<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Heart, Plus } from '@lucide/vue'

import type { BloodPressureEntry } from '@/features/health/types'
import type { HealthInterval } from '@/features/health/types'

import HealthBloodPressureChart from '@/features/health/components/HealthBloodPressureChart.vue'
import HealthBloodPressureFormDialog from '@/features/health/components/HealthBloodPressureFormDialog.vue'
import HealthBloodPressureListItem from '@/features/health/components/HealthBloodPressureListItem.vue'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { EmptyState } from '@/components/ui/empty-state'
import { ListPanel } from '@/components/ui/list-panel'
import { Select } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { useListPagination } from '@/composables/useListPagination'
import { useToasts } from '@/composables/useToasts'
import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import { useRecordsPerPage } from '@/features/config/composables/useRecordsPerPage'
import {
  useBloodPressureEntriesQuery,
  useBloodPressureSeriesQuery,
  useDeleteBloodPressureMutation,
} from '@/features/health/composables/useHealth'

const { t } = useI18n()
const toasts = useToasts()
const { data: currentUser } = useCurrentUser()
const units = computed(() => currentUser.value?.units ?? 'metric')

const INTERVAL_OPTIONS: HealthInterval[] = ['last_7_days', 'last_30_days', 'all_time']
const interval = ref<HealthInterval>('last_7_days')
const page = ref(1)
const { recordsPerPage } = useRecordsPerPage()

const listQuery = useBloodPressureEntriesQuery(page, recordsPerPage, interval)
const seriesQuery = useBloodPressureSeriesQuery(interval)

const entries = computed(() => listQuery.data.value?.records ?? [])
const totalCount = computed(() => listQuery.data.value?.total ?? 0)
const { totalPages, reset: resetPage } = useListPagination(page, totalCount, recordsPerPage)

const isPending = computed(() => listQuery.isPending.value)
const isError = computed(() => listQuery.isError.value)
const isEmpty = computed(() => !isPending.value && !isError.value && totalCount.value === 0)

const series = computed(() => seriesQuery.data.value?.records ?? [])
const bands = computed(() => seriesQuery.data.value?.bands ?? null)

watch(interval, resetPage)

const isFormOpen = ref(false)
const editingEntry = ref<BloodPressureEntry | null>(null)

function openAdd(): void {
  editingEntry.value = null
  isFormOpen.value = true
}

function openEdit(entry: BloodPressureEntry): void {
  editingEntry.value = entry
  isFormOpen.value = true
}

const isDeleteOpen = ref(false)
const entryToDelete = ref<BloodPressureEntry | null>(null)
const deleteMutation = useDeleteBloodPressureMutation()

function openDelete(entry: BloodPressureEntry): void {
  entryToDelete.value = entry
  isDeleteOpen.value = true
}

function confirmDelete(): void {
  const entry = entryToDelete.value
  if (!entry) {
    return
  }
  deleteMutation.mutate(entry.id, {
    onSuccess: () => {
      isDeleteOpen.value = false
      toasts.success(t('health.bloodPressure.delete.success'))
    },
    onError: () => {
      toasts.error(t('health.bloodPressure.delete.error'))
    },
  })
}
</script>

<template>
  <section class="flex flex-col gap-3">
    <header class="flex flex-col gap-1">
      <h1 class="text-page-title">{{ t('health.bloodPressure.title') }}</h1>
      <p class="text-body">{{ t('health.bloodPressure.subtitle') }}</p>
    </header>

    <div class="flex flex-wrap items-center gap-2">
      <Button @click="openAdd">
        <Plus class="size-4" aria-hidden="true" />
        {{ t('health.bloodPressure.logButton') }}
      </Button>
      <div class="ms-auto w-full sm:w-44">
        <Select v-model="interval" :aria-label="t('health.bloodPressure.interval.label')">
          <option v-for="option in INTERVAL_OPTIONS" :key="option" :value="option">
            {{ t(`health.bloodPressure.interval.${option}`) }}
          </option>
        </Select>
      </div>
    </div>

    <div class="grid items-start gap-3 lg:grid-cols-[minmax(0,1.7fr)_minmax(18rem,1fr)]">
      <HealthBloodPressureChart :entries="series" :bands="bands" />
      <ListPanel
        v-model:page="page"
        class="lg:max-h-[36rem] lg:overflow-y-auto"
        :is-loading="isPending"
        :is-error="isError"
        :is-empty="isEmpty"
        :show-header="false"
        :error-title="t('health.bloodPressure.error.title')"
        :error-description="t('health.bloodPressure.error.description')"
        :retry-label="t('health.bloodPressure.error.retry')"
        paginated
        :total-pages="totalPages"
        @retry="listQuery.refetch()"
      >
        <template #loading>
          <div class="divide-y divide-border" aria-busy="true">
            <div v-for="n in 6" :key="n" class="px-4 py-3">
              <Skeleton class="h-4 w-1/3" />
              <Skeleton class="mt-2 h-3 w-1/2" />
            </div>
          </div>
        </template>
        <template #empty>
          <EmptyState
            :title="t('health.bloodPressure.empty.title')"
            :description="t('health.bloodPressure.empty.description')"
            variant="first-time"
          >
            <template #icon>
              <Heart class="size-8" aria-hidden="true" />
            </template>
            <template #action>
              <Button @click="openAdd">
                <Plus class="size-4" aria-hidden="true" />
                {{ t('health.bloodPressure.logButton') }}
              </Button>
            </template>
          </EmptyState>
        </template>
        <ul class="divide-y divide-border">
          <li v-for="entry in entries" :key="entry.id">
            <HealthBloodPressureListItem
              :entry="entry"
              :units="units"
              @edit="openEdit"
              @delete="openDelete"
            />
          </li>
        </ul>
      </ListPanel>
    </div>

    <HealthBloodPressureFormDialog
      v-model:open="isFormOpen"
      :entry="editingEntry"
      :units="units"
      @success="toasts.success"
      @error="toasts.error"
    />
    <ConfirmDialog
      v-model:open="isDeleteOpen"
      :title="t('health.bloodPressure.delete.title')"
      :description="t('health.bloodPressure.delete.body')"
      :confirm-label="t('health.bloodPressure.delete.confirm')"
      :cancel-label="t('health.bloodPressure.delete.cancel')"
      :close-label="t('health.bloodPressure.delete.close')"
      :pending="deleteMutation.isPending.value"
      @confirm="confirmDelete"
    />
  </section>
</template>
