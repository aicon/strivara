<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'

import AppLogo from '@/components/AppLogo.vue'
import { Button } from '@/components/ui/button'
import { useAppConfig } from '@/features/config/composables/useAppConfig'
import { openNativeLogin } from '@/features/auth/services/mobileBridge'
import { useTelemetry } from '@/composables/useTelemetry'

const { t } = useI18n()
const { config } = useAppConfig()
const isOpening = ref(false)

/**
 * Asks the native host to show the password login surface.
 * This screen never collects credentials in the WebView.
 */
async function continueInApp(): Promise<void> {
  if (isOpening.value) {
    return
  }
  isOpening.value = true
  try {
    await openNativeLogin()
  } catch (error: unknown) {
    useTelemetry().captureError(error, { scope: 'MobileWebViewGateView.openNativeLogin' })
  } finally {
    isOpening.value = false
  }
}
</script>

<template>
  <!--
    Static Mobile WebView gate: Strivara branding + CTA into the native login
    menu. Intentionally has no username/password fields — credentials stay
    on the Flutter side only.
  -->
  <section
    class="mx-auto flex min-h-[70vh] w-full max-w-md flex-col items-center justify-center gap-6 px-4 py-10 text-center"
    data-testid="mobile-webview-gate"
  >
    <AppLogo width="64" height="64" class="size-16" />
    <div class="flex flex-col gap-2">
      <h1 class="text-page-title">{{ config.branding.appName }}</h1>
      <p class="text-muted-foreground">{{ t('login.mobileGate.subtitle') }}</p>
    </div>
    <Button
      type="button"
      class="w-full"
      :disabled="isOpening"
      data-testid="mobile-webview-open-native-login"
      @click="continueInApp"
    >
      {{ t('login.mobileGate.continueButton') }}
    </Button>
    <p class="text-sm text-muted-foreground">{{ t('login.mobileGate.hint') }}</p>
  </section>
</template>
