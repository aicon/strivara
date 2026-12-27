<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Check, Copy } from '@lucide/vue'

import type { GoogleHealthClientInput, GoogleHealthConfig } from '@/features/integrations/types'

import { Button } from '@/components/ui/button'
import { FormDialog } from '@/components/ui/form-dialog'
import { inputFieldClass } from '@/components/ui/input/fieldClasses'
import { Label } from '@/components/ui/label'
import { useToasts } from '@/composables/useToasts'
import { fetchGoogleHealthConfig } from '@/features/integrations/services/googleHealth'
import PasswordInput from '@/features/security/components/PasswordInput.vue'
import { getRuntimeBackendHost } from '@/services/runtime'

const open = defineModel<boolean>('open', { required: true })

defineProps<{
  /** Whether the connect flow is in flight. */
  pending: boolean
}>()

const emit = defineEmits<{
  submit: [input: GoogleHealthClientInput | null]
}>()

const { t } = useI18n()
const toasts = useToasts()

const clientId = ref('')
const clientSecret = ref('')
const config = ref<GoogleHealthConfig | null>(null)
const copied = ref(false)

const redirectUri = computed(() => {
  if (config.value?.redirectUri) {
    return config.value.redirectUri
  }
  const host = (getRuntimeBackendHost() ?? window.location.origin).replace(/\/+$/, '')
  return `${host}/google-health/callback`
})

const hasServerClient = computed(() => config.value?.hasServerClient ?? false)
const hasUserClient = computed(() => config.value?.hasUserClient ?? false)

const hasPartialCredentials = computed(() => {
  const hasId = clientId.value.trim().length > 0
  const hasSecret = clientSecret.value.trim().length > 0
  return hasId !== hasSecret
})

const canSubmit = computed(() => {
  if (hasPartialCredentials.value) {
    return false
  }
  const hasBoth = clientId.value.trim().length > 0 && clientSecret.value.trim().length > 0
  return hasBoth || hasUserClient.value || hasServerClient.value
})

watch(open, async (isOpen) => {
  if (!isOpen) {
    return
  }
  clientId.value = ''
  clientSecret.value = ''
  copied.value = false
  try {
    config.value = await fetchGoogleHealthConfig()
  } catch {
    config.value = null
  }
})

async function copyRedirectUri(): Promise<void> {
  try {
    await navigator.clipboard.writeText(redirectUri.value)
    copied.value = true
    toasts.success(t('settings.integrations.googleHealth.redirectUriCopied'))
    window.setTimeout(() => {
      copied.value = false
    }, 2000)
  } catch {
    toasts.error(t('settings.integrations.googleHealth.redirectUriCopyError'))
  }
}

function onSubmit(): void {
  if (!canSubmit.value) {
    return
  }
  const trimmedId = clientId.value.trim()
  const trimmedSecret = clientSecret.value.trim()
  if (trimmedId && trimmedSecret) {
    emit('submit', { clientId: trimmedId, clientSecret: trimmedSecret })
  } else {
    emit('submit', null)
  }
}
</script>

<template>
  <FormDialog
    v-model:open="open"
    :title="t('settings.integrations.googleHealth.connectTitle')"
    :description="t('settings.integrations.googleHealth.connectDescription')"
    :submit-label="t('settings.integrations.googleHealth.connect')"
    :cancel-label="t('settings.integrations.cancel')"
    :close-label="t('settings.integrations.close')"
    :submitting="pending"
    :can-submit="canSubmit"
    @submit="onSubmit"
  >
    <div class="flex flex-col gap-3">
      <div class="flex flex-col gap-1.5">
        <Label for="google-health-redirect-uri">
          {{ t('settings.integrations.googleHealth.redirectUriLabel') }}
        </Label>
        <div class="flex items-center gap-2">
          <input
            id="google-health-redirect-uri"
            :value="redirectUri"
            type="text"
            readonly
            :class="`${inputFieldClass} font-mono text-xs`"
          />
          <Button
            type="button"
            variant="outline"
            size="sm"
            :aria-label="t('settings.integrations.googleHealth.copyRedirectUri')"
            @click="copyRedirectUri"
          >
            <Check v-if="copied" class="size-4" aria-hidden="true" />
            <Copy v-else class="size-4" aria-hidden="true" />
          </Button>
        </div>
        <p class="text-hint">{{ t('settings.integrations.googleHealth.redirectUriHint') }}</p>
      </div>

      <p v-if="hasUserClient" class="text-hint">
        {{ t('settings.integrations.googleHealth.userClientAvailable') }}
      </p>
      <p v-else-if="hasServerClient" class="text-hint">
        {{ t('settings.integrations.googleHealth.serverClientAvailable') }}
      </p>

      <div class="flex flex-col gap-1.5">
        <Label for="google-health-client-id">
          {{ t('settings.integrations.googleHealth.clientId') }}
        </Label>
        <input
          id="google-health-client-id"
          v-model="clientId"
          type="text"
          autocomplete="off"
          :placeholder="t('settings.integrations.googleHealth.clientIdPlaceholder')"
          :disabled="pending"
          :class="inputFieldClass"
        />
      </div>

      <div class="flex flex-col gap-1.5">
        <Label for="google-health-client-secret">
          {{ t('settings.integrations.googleHealth.clientSecret') }}
        </Label>
        <PasswordInput
          id="google-health-client-secret"
          v-model="clientSecret"
          name="google-health-client-secret"
          autocomplete="off"
          :disabled="pending"
          :placeholder="t('settings.integrations.googleHealth.clientSecret')"
        />
      </div>

      <p class="text-hint">{{ t('settings.integrations.googleHealth.connectHint') }}</p>
    </div>
  </FormDialog>
</template>
