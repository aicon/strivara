<script setup lang="ts">
import { onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import { useQueryClient } from '@tanstack/vue-query'
import { LoaderCircle } from '@lucide/vue'

import { useToasts } from '@/composables/useToasts'
import { completeGoogleHealthLink } from '@/features/integrations/services/googleHealth'
import { queryKeys } from '@/services/queryKeys'

/**
 * Handles the Google Health OAuth2 redirect. Google sends the browser back
 * with `state` + `code` (or `error`); we exchange them server-side, refresh
 * the profile so the integrations zone reflects the new link, then return to
 * the settings page.
 */
const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const toasts = useToasts()
const client = useQueryClient()

onMounted(async () => {
  const oauthError = typeof route.query.error === 'string' ? route.query.error : ''
  const state = typeof route.query.state === 'string' ? route.query.state : ''
  const code = typeof route.query.code === 'string' ? route.query.code : ''

  if (oauthError || !state || !code) {
    toasts.error(t('settings.integrations.googleHealth.connectError'))
    await router.replace({ name: 'settings-integrations' })
    return
  }

  try {
    await completeGoogleHealthLink(state, code)
    await client.invalidateQueries({ queryKey: queryKeys.profile.all() })
    toasts.success(t('settings.integrations.googleHealth.linkSuccess'))
  } catch {
    toasts.error(t('settings.integrations.googleHealth.connectError'))
  } finally {
    await router.replace({ name: 'settings-integrations' })
  }
})
</script>

<template>
  <div class="flex min-h-[50vh] flex-col items-center justify-center gap-3">
    <LoaderCircle class="size-8 animate-spin text-muted-foreground" aria-hidden="true" />
    <p class="text-body">{{ t('settings.integrations.googleHealth.completing') }}</p>
  </div>
</template>
