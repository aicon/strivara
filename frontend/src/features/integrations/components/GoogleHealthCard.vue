<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ChevronDown } from '@lucide/vue'

import type { DateRange, GoogleHealthClientInput } from '@/features/integrations/types'

import GoogleHealthConnectDialog from '@/features/integrations/components/GoogleHealthConnectDialog.vue'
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
  useUnlinkGoogleHealthMutation,
} from '@/features/integrations/composables/useIntegrations'
import {
  authorizeGoogleHealth,
  setGoogleHealthClient,
} from '@/features/integrations/services/googleHealth'

const props = defineProps<{
  /** Whether a Google Health account is currently connected. */
  linked: boolean
}>()

const { t } = useI18n()
const toasts = useToasts()

const activitiesMutation = useRetrieveGoogleHealthActivitiesMutation()
const unlinkMutation = useUnlinkGoogleHealthMutation()

const isConnectOpen = ref(false)
const isActivitiesOpen = ref(false)
const isUnlinkOpen = ref(false)
const isConnecting = ref(false)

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
        <div class="flex items-center gap-2">
          <h2 class="text-card-heading">{{ t('settings.integrations.googleHealth.title') }}</h2>
          <Badge v-if="props.linked" variant="secondary">
            {{ t('settings.integrations.connected') }}
          </Badge>
        </div>
        <p class="text-hint">{{ t('settings.integrations.googleHealth.subtitle') }}</p>
      </div>
    </div>

    <Button v-if="!props.linked" size="sm" @click="isConnectOpen = true">
      {{ t('settings.integrations.connect') }}
    </Button>

    <DropdownMenu v-else>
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
        <DropdownMenuSeparator />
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

    <GoogleHealthConnectDialog
      v-model:open="isConnectOpen"
      :pending="isConnecting"
      @submit="connectGoogleHealth"
    />

    <RetrieveRangeDialog
      v-model:open="isActivitiesOpen"
      :title="t('settings.integrations.googleHealth.retrieveActivitiesTitle')"
      :pending="activitiesMutation.isPending.value"
      @submit="onRetrieveActivities"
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
