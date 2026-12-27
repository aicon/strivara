<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import { Card } from '@/components/ui/card'
import { usePublicServerSettings } from '@/features/config/composables/usePublicServerSettings'

const { t } = useI18n()
const { serverSettings } = usePublicServerSettings()
const contactEmail = computed(() => (serverSettings.value.privacy_contact_email ?? '').trim())
</script>

<template>
  <main class="mx-auto flex max-w-3xl flex-col gap-6 px-4 py-10">
    <header class="flex flex-col gap-1">
      <h1 class="text-page-title">{{ t('app.privacy.title') }}</h1>
      <p class="text-hint">{{ t('app.privacy.subtitle') }}</p>
    </header>

    <Card class="flex flex-col gap-5 p-6">
      <section class="flex flex-col gap-1.5">
        <h2 class="text-card-heading">{{ t('app.privacy.ownershipTitle') }}</h2>
        <p class="text-body">{{ t('app.privacy.ownershipBody') }}</p>
      </section>

      <section class="flex flex-col gap-1.5">
        <h2 class="text-card-heading">{{ t('app.privacy.mobileTitle') }}</h2>
        <p class="text-body">{{ t('app.privacy.mobileBody') }}</p>
        <ul class="text-body list-disc space-y-1 pl-5">
          <li>{{ t('app.privacy.mobileGps') }}</li>
          <li>{{ t('app.privacy.mobileBle') }}</li>
        </ul>
      </section>

      <section class="flex flex-col gap-1.5">
        <h2 class="text-card-heading">{{ t('app.privacy.healthConnectTitle') }}</h2>
        <p class="text-body">{{ t('app.privacy.healthConnectBody') }}</p>
        <ul class="text-body list-disc space-y-1 pl-5">
          <li>{{ t('app.privacy.healthConnectRead') }}</li>
          <li>{{ t('app.privacy.healthConnectWrite') }}</li>
        </ul>
      </section>

      <section class="flex flex-col gap-1.5">
        <h2 class="text-card-heading">{{ t('app.privacy.googleHealthTitle') }}</h2>
        <p class="text-body">{{ t('app.privacy.googleHealthBody') }}</p>
        <ul class="text-body list-disc space-y-1 pl-5">
          <li>{{ t('app.privacy.scopeActivity') }}</li>
          <li>{{ t('app.privacy.scopeLocation') }}</li>
          <li>{{ t('app.privacy.scopeMetrics') }}</li>
        </ul>
      </section>

      <section class="flex flex-col gap-1.5">
        <h2 class="text-card-heading">{{ t('app.privacy.limitedUseTitle') }}</h2>
        <p class="text-body">{{ t('app.privacy.limitedUseBody') }}</p>
      </section>

      <section class="flex flex-col gap-1.5">
        <h2 class="text-card-heading">{{ t('app.privacy.securityTitle') }}</h2>
        <p class="text-body">{{ t('app.privacy.securityBody') }}</p>
      </section>

      <section class="flex flex-col gap-1.5">
        <h2 class="text-card-heading">{{ t('app.privacy.revocationTitle') }}</h2>
        <p class="text-body">{{ t('app.privacy.revocationBody') }}</p>
        <ul class="text-body list-disc space-y-1 pl-5">
          <li>{{ t('app.privacy.revocationUnlink') }}</li>
          <li>{{ t('app.privacy.revocationActivities') }}</li>
          <li>{{ t('app.privacy.revocationAccount') }}</li>
        </ul>
      </section>

      <section class="flex flex-col gap-1.5">
        <h2 class="text-card-heading">{{ t('app.privacy.contactTitle') }}</h2>
        <p v-if="contactEmail" class="text-body">
          {{ t('app.privacy.contactEmailPrefix') }}
          <a :href="`mailto:${contactEmail}`" class="underline">{{ contactEmail }}</a>.
        </p>
        <p v-else class="text-body">{{ t('app.privacy.contactFallback') }}</p>
      </section>
    </Card>
  </main>
</template>
