<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { Moon, Sun, SunMoon, type LucideIcon } from '@lucide/vue'

import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { useTheme, type ThemePreference } from '@/composables/useTheme'

const { t } = useI18n()
const { preference, setPreference } = useTheme()

const options: { value: ThemePreference; icon: LucideIcon }[] = [
  { value: 'system', icon: SunMoon },
  { value: 'light', icon: Sun },
  { value: 'dark', icon: Moon },
]

const labels = computed(() => ({
  system: t('app.theme.system'),
  light: t('app.theme.light'),
  dark: t('app.theme.dark'),
}))

const current = computed(
  () =>
    options.find((option) => option.value === preference.value) ?? {
      value: 'system' as const,
      icon: SunMoon,
    },
)
</script>

<template>
  <DropdownMenu>
    <DropdownMenuTrigger as-child>
      <Button
        type="button"
        variant="outline"
        size="icon-sm"
        :aria-label="t('app.theme.label')"
        :title="labels[current.value]"
      >
        <component :is="current.icon" class="size-4" aria-hidden="true" />
      </Button>
    </DropdownMenuTrigger>
    <DropdownMenuContent align="end" class="flex min-w-0 flex-row gap-1">
      <DropdownMenuItem
        v-for="option in options"
        :key="option.value"
        class="size-8 justify-center px-0"
        :class="option.value === preference ? 'bg-accent text-accent-foreground' : ''"
        :aria-label="labels[option.value]"
        :title="labels[option.value]"
        @select="setPreference(option.value)"
      >
        <component :is="option.icon" class="size-4" aria-hidden="true" />
      </DropdownMenuItem>
    </DropdownMenuContent>
  </DropdownMenu>
</template>
