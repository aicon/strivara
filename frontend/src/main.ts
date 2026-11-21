import '@fontsource-variable/inter'
import './assets/main.css'

import { createApp } from 'vue'
import { createPinia } from 'pinia'

import App from './App.vue'
import router from './router'
import i18n, { getInitialLocale, loadLocaleMessages, setI18nLocale } from './i18n'
import { initTheme } from './composables/useTheme'
import { loadAppConfig } from './features/config/composables/useAppConfig'
import { useTelemetry } from './composables/useTelemetry'
import { useToasts } from './composables/useToasts'
import { VueQueryPlugin, vueQueryOptions } from './plugins/vueQuery'
import { isMobileWebView } from './features/auth/services/mobileBridge'
import { onSessionExpired } from './services/sessionExpiry'
import { holdAccountLocaleUntilInitial, useAuthStore } from './features/auth/stores/auth'

// Apply the theme synchronously, before any async work, to avoid a flash of
// the wrong color scheme on first paint.
initTheme()

/**
 * Boots the application after runtime config and the initial locale are
 * loaded, avoiding a flash of untranslated content.
 */
async function bootstrap(): Promise<void> {
  const initialLocale = getInitialLocale()
  // The API host comes from `/env.js`, which has already run, so the cookie
  // refresh does not need public settings or the locale bundles. Hold the
  // account-language switch until the initial locale is applied, then let it
  // finish without blocking the first paint.
  const releaseAccountLocale = holdAccountLocaleUntilInitial()
  const configPromise = loadAppConfig()
  const localePromise = loadLocaleMessages(initialLocale)

  const app = createApp(App)
  const pinia = createPinia()

  app.config.errorHandler = (error, _instance, info) => {
    useTelemetry().captureError(error, { info })
    useToasts().error(i18n.global.t('app.error.toast'))
  }

  app.use(pinia)
  app.use(i18n)
  app.use(VueQueryPlugin, vueQueryOptions)

  // When a mid-session token refresh fails terminally, try a WebView ticket
  // recovery first; otherwise drop local auth and send the user to login/gate.
  const authStore = useAuthStore()
  onSessionExpired(() => {
    void (async () => {
      if (isMobileWebView() && !authStore.suppressAutoTicket) {
        const recovered = await authStore.tryRecoverWebViewSession()
        if (recovered) {
          return
        }
      }
      if (authStore.handleSessionExpired() && router.currentRoute.value.name !== 'login') {
        void router.replace({ name: 'login', query: { sessionExpired: 'true' } })
      }
    })()
  })

  const sessionPromise = authStore.restoreSession()

  try {
    await localePromise
    setI18nLocale(initialLocale)
  } finally {
    releaseAccountLocale()
  }
  // Config and the cookie refresh overlap. Mount waits for both, so a
  // protected route still cannot render before the session result is known.
  await Promise.all([configPromise, sessionPromise])

  app.use(router)

  await router.isReady()

  app.mount('#app')
}

void bootstrap().catch((error: unknown) => {
  useTelemetry().captureError(error, { scope: 'bootstrap', fatal: true })
  const message = document.createElement('p')
  message.className = 'p-8 font-sans'
  message.textContent = 'Something went wrong while starting the app. Please refresh.'
  document.body.replaceChildren(message)
})
