<script setup lang="ts">
/**
 * Login route entry: desktop keeps {@link LoginView}; Mobile WebView shows the
 * static gate with no password fields. {@link LoginView} itself is untouched.
 */
import { isMobileWebView } from '@/features/auth/services/mobileBridge'
import LoginView from '@/features/auth/views/LoginView.vue'
import MobileWebViewGateView from '@/features/auth/views/MobileWebViewGateView.vue'

const showMobileGate = isMobileWebView()
</script>

<template>
  <MobileWebViewGateView v-if="showMobileGate" />
  <LoginView v-else />
</template>
