<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ChevronDown } from '@lucide/vue'

import type {
  DateRange,
  GoogleHealthClientInput,
  GoogleHealthSyncSettings,
} from '@/features/integrations/types'

import GoogleHealthConnectDialog from '@/features/integrations/components/GoogleHealthConnectDialog.vue'
import GoogleHealthSyncSettingsDialog from '@/features/integrations/components/GoogleHealthSyncSettingsDialog.vue'
import RetrieveRangeDialog from '@/features/integrations/components/RetrieveRangeDialog.vue'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { INTEGRATION_LOGOS } from '@/constants/integrationLogos'
import { useToasts } from '@/composables/useToasts'
import {
  useRetrieveGoogleHealthActivitiesMutation,
  useRetrieveGoogleHealthHealthMutation,
  useUnlinkGoogleHealthMutation,
} from '@/features/integrations/composables/useIntegrations'
import {
  authorizeGoogleHealth,
  fetchGoogleHealthConfig,
  setGoogleHealthClient,
  updateGoogleHealthSyncSettings,
} from '@/features/integrations/services/googleHealth'

const props = withDefaults(
  defineProps<{
    /** Whether a Google Health account is currently connected. */
    linked: boolean
    /** Whether the connected token is missing the sleep scope (legacy boolean fallback). */
    missingSleepScope?: boolean
    /** Canonical OAuth scope keys missing from the connected token. */
    missingScopes?: string[]
  }>(),
  {
    missingSleepScope: false,
    missingScopes: () => [],
  },
)

const { t } = useI18n()
const toasts = useToasts()

const KNOWN_SCOPE_KEYS = new Set(['activity', 'location', 'metrics', 'sleep'])

const effectiveMissingScopes = computed<string[]>(() => {
  if (props.missingScopes.length > 0) {
    return props.missingScopes
  }
  return props.missingSleepScope ? ['sleep'] : []
})

const hasMissingScopes = computed(() => effectiveMissingScopes.value.length > 0)

const missingScopeLabels = computed(() =>
  effectiveMissingScopes.value
    .map((key) =>
      KNOWN_SCOPE_KEYS.has(key)
        ? t(`settings.integrations.googleHealth.scopeLabels.${key}`)
        : key,
    )
    .join(', '),
)

const activitiesMutation = useRetrieveGoogleHealthActivitiesMutation()
const healthMutation = useRetrieveGoogleHealthHealthMutation()
const unlinkMutation = useUnlinkGoogleHealthMutation()

const isConnectOpen = ref(false)
const isSyncSettingsOpen = ref(false)
const isActivitiesOpen = ref(false)
const isHealthOpen = ref(false)
const isUnlinkOpen = ref(false)
const isConnecting = ref(false)
const isSavingSyncSettings = ref(false)
const configLoaded = ref(false)
const configError = ref(false)
const syncActivities = ref(true)
const syncHealth = ref(true)

const activeAutoSyncText = computed(() => {
  const parts: string[] = []
  if (syncActivities.value) {
    parts.push(t('settings.integrations.googleHealth.autoSyncActivitiesShort'))
  }
  if (syncHealth.value) {
    parts.push(t('settings.integrations.googleHealth.autoSyncHealthShort'))
  }
  if (parts.length === 0) {
    return t('settings.integrations.googleHealth.autoSyncOff')
  }
  return parts.join(', ')
})

watch(
  () => props.linked,
  async (linked) => {
    if (!linked) {
      configLoaded.value = false
      configError.value = false
      syncActivities.value = true
      syncHealth.value = true
      return
    }
    configLoaded.value = false
    configError.value = false
    try {
      const cfg = await fetchGoogleHealthConfig()
      syncActivities.value = cfg.syncActivities ?? true
      syncHealth.value = cfg.syncHealth ?? true
      configLoaded.value = true
    } catch (err) {
      // Avoid showing misleading default sync labels when config cannot be loaded.
      console.error('Failed to load Google Health config:', err)
      configLoaded.value = false
      configError.value = true
    }
  },
  { immediate: true },
)

async function onSaveSyncSettings(settings: GoogleHealthSyncSettings): Promise<void> {
  isSavingSyncSettings.value = true
  try {
    const saved = await updateGoogleHealthSyncSettings(settings)
    syncActivities.value = saved.syncActivities
    syncHealth.value = saved.syncHealth
    configLoaded.value = true
    configError.value = false
    isSyncSettingsOpen.value = false
    toasts.success(t('settings.integrations.googleHealth.syncSettingsSaved'))
  } catch {
    toasts.error(t('settings.integrations.googleHealth.syncSettingsError'))
  } finally {
    isSavingSyncSettings.value = false
  }
}

/**
 * Optionally saves per-user OAuth client credentials, requests an authorization
 * URL + CSRF state from the server, and redirects the browser to Google.
 */
async function connectGoogleHealth(input: GoogleHealthClientInput | null): Promise<void> {
  isConnecting.value = true
  try {
    if (input !== null) {
      await setGoogleHealthClient(input)
    }
    const { authorizationUrl } = await authorizeGoogleHealth()
    window.location.assign(authorizationUrl)
  } catch {
    isConnecting.value = false
    toasts.error(t('settings.integrations.googleHealth.connectError'))
  }
}

function onRetrieveActivities(range: DateRange): void {
  activitiesMutation.mutate(range, {
    onSuccess: () => {
      isActivitiesOpen.value = false
      toasts.info(t('settings.integrations.googleHealth.retrievingActivities'))
    },
    onError: () => toasts.error(t('settings.integrations.googleHealth.retrieveActivitiesError')),
  })
}

function onRetrieveHealth(range: DateRange): void {
  healthMutation.mutate(range, {
    onSuccess: () => {
      isHealthOpen.value = false
      toasts.info(t('settings.integrations.googleHealth.retrievingHealth'))
    },
    onError: () => toasts.error(t('settings.integrations.googleHealth.retrieveHealthError')),
  })
}

function confirmUnlink(): void {
  unlinkMutation.mutate(undefined, {
    onSuccess: () => {
      isUnlinkOpen.value = false
      toasts.success(t('settings.integrations.googleHealth.unlinkSuccess'))
    },
    onError: () => toasts.error(t('settings.integrations.googleHealth.unlinkError')),
  })
}
</script>

<template>
  <Card class="flex flex-wrap items-center justify-between gap-3">
    <div class="flex min-w-0 items-center gap-3">
      <img
        :src="INTEGRATION_LOGOS.googleHealth"
        :alt="t('settings.integrations.googleHealth.title')"
        class="size-10 shrink-0 rounded object-contain"
      />
      <div class="min-w-0">
        <div class="flex flex-wrap items-center gap-2">
          <h2 class="text-card-heading">{{ t('settings.integrations.googleHealth.title') }}</h2>
          <Badge v-if="props.linked" variant="secondary">
            {{ t('settings.integrations.connected') }}
          </Badge>
          <span
            v-if="props.linked && configLoaded && !configError"
            class="text-hint inline-flex shrink-0 items-center whitespace-nowrap rounded-full border border-border/60 bg-muted/40 px-2 py-0.5 text-xs"
          >
            {{ activeAutoSyncText }}
          </span>
          <Badge v-if="props.linked && hasMissingScopes" variant="warning">
            {{ t('settings.integrations.googleHealth.missingScopesBadge') }}
          </Badge>
        </div>
        <p class="text-hint">{{ t('settings.integrations.googleHealth.subtitle') }}</p>
        <p v-if="props.linked && hasMissingScopes" class="text-hint mt-1">
          {{ t('settings.integrations.googleHealth.missingScopesHint', { scopes: missingScopeLabels }) }}
        </p>
      </div>
    </div>

    <Button v-if="!props.linked" size="sm" @click="isConnectOpen = true">
      {{ t('settings.integrations.connect') }}
    </Button>

    <div v-else class="flex flex-wrap items-center gap-2">
      <Button
        v-if="hasMissingScopes"
        variant="outline"
        size="sm"
        @click="isConnectOpen = true"
      >
        {{ t('settings.integrations.relink') }}
      </Button>
      <DropdownMenu>
        <DropdownMenuTrigger as-child>
          <Button variant="outline" size="sm">
            {{ t('settings.integrations.options') }}
            <ChevronDown class="size-4" aria-hidden="true" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" class="w-56">
          <DropdownMenuItem @select="isActivitiesOpen = true">
            {{ t('settings.integrations.retrieveActivities') }}
          </DropdownMenuItem>
          <DropdownMenuItem @select="isHealthOpen = true">
            {{ t('settings.integrations.googleHealth.retrieveHealth') }}
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem @select="isSyncSettingsOpen = true">
            {{ t('settings.integrations.googleHealth.syncSettings') }}
          </DropdownMenuItem>
          <DropdownMenuItem @select="isConnectOpen = true">
            {{ t('settings.integrations.relink') }}
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            class="text-destructive hover:bg-destructive/10 hover:text-destructive focus:bg-destructive/10 focus:text-destructive data-[highlighted]:bg-destructive/10 data-[highlighted]:text-destructive"
            @select="isUnlinkOpen = true"
          >
            {{ t('settings.integrations.unlink') }}
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>

    <GoogleHealthConnectDialog
      v-model:open="isConnectOpen"
      :pending="isConnecting"
      @submit="connectGoogleHealth"
    />

    <GoogleHealthSyncSettingsDialog
      v-model:open="isSyncSettingsOpen"
      :sync-activities="syncActivities"
      :sync-health="syncHealth"
      :pending="isSavingSyncSettings"
      @submit="onSaveSyncSettings"
    />

    <RetrieveRangeDialog
      v-model:open="isActivitiesOpen"
      :title="t('settings.integrations.googleHealth.retrieveActivitiesTitle')"
      :pending="activitiesMutation.isPending.value"
      @submit="onRetrieveActivities"
    />

    <RetrieveRangeDialog
      v-model:open="isHealthOpen"
      :title="t('settings.integrations.googleHealth.retrieveHealthTitle')"
      :pending="healthMutation.isPending.value"
      @submit="onRetrieveHealth"
    />

    <ConfirmDialog
      v-model:open="isUnlinkOpen"
      :title="t('settings.integrations.googleHealth.unlinkTitle')"
      :description="t('settings.integrations.googleHealth.unlinkBody')"
      :confirm-label="t('settings.integrations.unlink')"
      :cancel-label="t('settings.integrations.cancel')"
      :close-label="t('settings.integrations.close')"
      :pending="unlinkMutation.isPending.value"
      @confirm="confirmUnlink"
    />
  </Card>
</template>
