<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { Pencil, Trash2 } from '@lucide/vue'

import type { Goal } from '@/features/goals/types'
import type { Schemas } from '@/types'

import {
  ACTIVITY_TYPE_ICONS,
  ACTIVITY_TYPE_LABEL_KEYS,
  GOAL_METRIC_LABEL_KEYS,
  INTERVAL_LABEL_KEYS,
  formatGoalDuration,
  metersToDistanceValue,
  metersToElevationValue,
} from '@/features/goals/utils/goalFormat'

const props = defineProps<{
  /** The goal to render. */
  goal: Goal
  /** The viewer's measurement system, used for distance/elevation display. */
  units: Schemas['Units']
}>()

const emit = defineEmits<{
  edit: [goal: Goal]
  delete: [goal: Goal]
}>()

const { t } = useI18n()

/** Resolves an i18n key, or a safe fallback — `t(undefined)` throws and trips ErrorBoundary. */
function tKey(key: string | undefined, fallback: string): string {
  return key ? t(key) : fallback
}

/** The activity icon for the goal's activity type (steps use the foot icon). */
const activityIcon = computed(() =>
  props.goal.goalType === 'steps'
    ? ACTIVITY_TYPE_ICONS.foot
    : (ACTIVITY_TYPE_ICONS[props.goal.activityType] ?? ACTIVITY_TYPE_ICONS.run),
)

/** Row title: steps goals are not tied to a single sport. */
const activityLabel = computed(() =>
  props.goal.goalType === 'steps'
    ? t(GOAL_METRIC_LABEL_KEYS.steps)
    : tKey(ACTIVITY_TYPE_LABEL_KEYS[props.goal.activityType], props.goal.activityType),
)

/** The unit suffix for a distance target. */
const distanceUnit = computed(() =>
  props.units === 'imperial' ? t('settings.goals.unit.miles') : t('settings.goals.unit.km'),
)

/** The unit suffix for an elevation target. */
const elevationUnit = computed(() =>
  props.units === 'imperial' ? t('settings.goals.unit.feet') : t('settings.goals.unit.meters'),
)

/** The formatted target value, expressed in the viewer's units. */
const targetText = computed<string>(() => {
  const goal = props.goal
  switch (goal.goalType) {
    case 'calories':
      return `${goal.calories ?? 0} ${t('settings.goals.unit.calories')}`
    case 'activities':
      return `${goal.activitiesNumber ?? 0}`
    case 'distance':
      return `${metersToDistanceValue(goal.distanceMeters ?? 0, props.units)} ${distanceUnit.value}`
    case 'elevation':
      return `${metersToElevationValue(goal.elevationMeters ?? 0, props.units)} ${elevationUnit.value}`
    case 'duration':
      return formatGoalDuration(goal.durationSeconds ?? 0)
    case 'steps':
      return `${goal.steps ?? 0} ${t('settings.goals.unit.steps')}`
  }
  return ''
})

/** The interval · metric · target summary shown beneath the activity name. */
const summary = computed(() => {
  const interval = tKey(INTERVAL_LABEL_KEYS[props.goal.interval], props.goal.interval)
  if (props.goal.goalType === 'steps') {
    return `${interval} · ${targetText.value}`
  }
  const metric = tKey(GOAL_METRIC_LABEL_KEYS[props.goal.goalType], props.goal.goalType)
  return `${interval} · ${metric} · ${targetText.value}`
})
</script>

<template>
  <div class="flex items-center gap-3 px-4 py-3">
    <div
      class="flex size-10 shrink-0 items-center justify-center rounded-input bg-muted-foreground/15 text-muted-foreground"
    >
      <component :is="activityIcon" class="size-5" aria-hidden="true" />
    </div>

    <div class="min-w-0 flex-1">
      <p class="truncate font-medium text-foreground">{{ activityLabel }}</p>
      <p class="truncate text-hint">{{ summary }}</p>
    </div>

    <div class="flex shrink-0 items-center gap-1">
      <button
        type="button"
        class="inline-flex size-8 items-center justify-center rounded-input text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-ring/30"
        :aria-label="t('settings.goals.list.edit', { name: activityLabel })"
        @click="emit('edit', goal)"
      >
        <Pencil class="size-4" aria-hidden="true" />
      </button>
      <button
        type="button"
        class="inline-flex size-8 items-center justify-center rounded-input text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-destructive/30"
        :aria-label="t('settings.goals.list.delete', { name: activityLabel })"
        @click="emit('delete', goal)"
      >
        <Trash2 class="size-4" aria-hidden="true" />
      </button>
    </div>
  </div>
</template>
