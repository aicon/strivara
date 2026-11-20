/**
 * Render-provider registration. Leaflet and Chart.js stay out of the first
 * page load: a view that actually mounts a map or a chart asks for its own
 * provider, and the existing seam plus readiness flag tell that view when the
 * library can draw.
 */
import { readonly, ref, type Ref } from 'vue'

import { useTelemetry } from '@/composables/useTelemetry'
import { setChartProvider } from '@/composables/useChartProvider'
import { setMapProvider } from '@/composables/useMapProvider'
import { useAppConfig } from '@/features/config/composables/useAppConfig'

import type { LeafletMapProviderConfig } from './leafletMapProvider'

const mapReady = ref(false)
const chartReady = ref(false)

let mapPromise: Promise<void> | null = null
let chartPromise: Promise<void> | null = null

/** Which concrete renderer a mounted view is waiting on. */
export type RenderProviderKind = 'map' | 'chart'

/**
 * Reactive readiness of one render provider. Map views wait on the map flag
 * and chart views wait on the chart flag, so opening a chart does not also
 * download Leaflet.
 *
 * @param kind - The provider the calling view is about to mount.
 * @returns A readonly ref that becomes `true` once that provider is installed.
 */
export function useRenderProvidersReady(kind: RenderProviderKind): Ref<boolean> {
  const ready = kind === 'map' ? mapReady : chartReady
  if (!ready.value) {
    void ensureRenderProvider(kind).catch((error: unknown) => {
      useTelemetry().captureError(error, { scope: 'renderProvider', kind })
    })
  }
  return readonly(ready) as Ref<boolean>
}

/**
 * Loads and installs one render provider. Repeated calls share one import.
 *
 * @param kind - The provider to load.
 * @param mapConfig - Tile configuration used when loading the map provider.
 * @returns A promise that resolves once that provider is installed.
 */
export function ensureRenderProvider(
  kind: RenderProviderKind,
  mapConfig?: LeafletMapProviderConfig,
): Promise<void> {
  if (kind === 'map') {
    mapPromise ??= loadMapProvider(mapConfig).catch((error: unknown) => {
      mapPromise = null
      throw error
    })
    return mapPromise
  }
  chartPromise ??= loadChartProvider().catch((error: unknown) => {
    chartPromise = null
    throw error
  })
  return chartPromise
}

/**
 * Loads both render providers. Views should call {@link ensureRenderProvider}
 * for the one they display; this remains for a caller that really needs both.
 *
 * @param mapConfig - Public tile-server configuration for Leaflet.
 * @returns A promise that resolves once both providers are installed.
 */
export function registerRenderProviders(mapConfig: LeafletMapProviderConfig = {}): Promise<void> {
  return Promise.all([ensureRenderProvider('map', mapConfig), ensureRenderProvider('chart')]).then(
    () => undefined,
  )
}

/** Imports Leaflet and installs it on the map seam. */
async function loadMapProvider(mapConfig?: LeafletMapProviderConfig): Promise<void> {
  const { config } = useAppConfig()
  const { createLeafletMapProvider } = await import('./leafletMapProvider')
  setMapProvider(
    createLeafletMapProvider({
      tileUrl: mapConfig?.tileUrl ?? config.value.map.tileUrl,
      attribution: mapConfig?.attribution ?? config.value.map.attribution,
    }),
  )
  mapReady.value = true
}

/** Imports Chart.js and installs it on the chart seam. */
async function loadChartProvider(): Promise<void> {
  const { createChartJsChartProvider } = await import('./chartJsChartProvider')
  setChartProvider(createChartJsChartProvider())
  chartReady.value = true
}
