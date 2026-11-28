<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import { useTheme, type ThemePreference } from '@/composables/useTheme'

const { t } = useI18n()
const { preference, setPreference } = useTheme()

const options: ThemePreference[] = ['system', 'light', 'dark']
const labels = computed(() => ({
  system: t('app.theme.system'),
  light: t('app.theme.light'),
  dark: t('app.theme.dark'),
}))

function onChange(event: Event): void {
  const value = (event.target as HTMLSelectElement).value
  if (value === 'system' || value === 'light' || value === 'dark') {
    setPreference(value)
  }
}
</script>

<template>
  <label class="flex items-center gap-2">
    <span class="sr-only">{{ t('app.theme.label') }}</span>
    <select
      :value="preference"
      class="rounded-input border border-input bg-background px-2 py-1.5 text-meta text-foreground"
      @change="onChange"
    >
      <option v-for="option in options" :key="option" :value="option">
        {{ labels[option] }}
      </option>
    </select>
  </label>
</template>
