<script setup lang="ts">
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type { GoogleHealthSyncSettings } from '@/features/integrations/types'

import { FormDialog } from '@/components/ui/form-dialog'
import { Switch } from '@/components/ui/switch'

const open = defineModel<boolean>('open', { required: true })

const props = defineProps<{
  /** Currently saved automatic activity sync preference. */
  syncActivities: boolean
  /** Currently saved automatic daily health sync preference. */
  syncHealth: boolean
  /** Whether the save request is in flight. */
  pending: boolean
}>()

const emit = defineEmits<{
  submit: [settings: GoogleHealthSyncSettings]
}>()

const { t } = useI18n()

const localActivities = ref(props.syncActivities)
const localHealth = ref(props.syncHealth)

watch(open, (isOpen) => {
  if (!isOpen) {
    return
  }
  localActivities.value = props.syncActivities
  localHealth.value = props.syncHealth
})

function onSubmit(): void {
  emit('submit', {
    syncActivities: localActivities.value,
    syncHealth: localHealth.value,
  })
}
</script>

<template>
  <FormDialog
    v-model:open="open"
    :title="t('settings.integrations.googleHealth.syncSettingsTitle')"
    :description="t('settings.integrations.googleHealth.syncSettingsDescription')"
    :submit-label="t('settings.integrations.googleHealth.syncSettingsSave')"
    :cancel-label="t('settings.integrations.cancel')"
    :close-label="t('settings.integrations.close')"
    :submitting="pending"
    :can-submit="true"
    @submit="onSubmit"
  >
    <div class="flex flex-col gap-3">
      <Switch v-model="localActivities" :disabled="pending">
        {{ t('settings.integrations.googleHealth.syncActivitiesLabel') }}
      </Switch>
      <Switch v-model="localHealth" :disabled="pending">
        {{ t('settings.integrations.googleHealth.syncHealthLabel') }}
      </Switch>
      <p class="text-hint">
        {{ t('settings.integrations.googleHealth.syncSettingsHint') }}
      </p>
    </div>
  </FormDialog>
</template>
