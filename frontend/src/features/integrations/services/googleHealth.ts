import type {
  DateRange,
  GoogleHealthAuthorizeResult,
  GoogleHealthClientInput,
  GoogleHealthConfig,
  GoogleHealthSyncSettings,
} from '@/features/integrations/types'

import { apiFetch } from '@/services/http'

interface GoogleHealthConfigDto {
  has_server_client: boolean
  has_user_client: boolean
  redirect_uri: string
  scopes: string[]
  missing_sleep_scope?: boolean
  missing_scopes?: string[]
  sync_activities?: boolean
  sync_health?: boolean
}

interface GoogleHealthSyncSettingsDto {
  sync_activities: boolean
  sync_health: boolean
}

interface GoogleHealthAuthorizeDto {
  authorization_url: string
  state: string
}

/**
 * Fetches Google Health OAuth configuration (whether server defaults exist and
 * the canonical callback URI to register in Google Cloud Console).
 */
export async function fetchGoogleHealthConfig(): Promise<GoogleHealthConfig> {
  const dto = await apiFetch<GoogleHealthConfigDto>('/google-health/config')
  const missingSleepScope = dto.missing_sleep_scope ?? false
  const missingScopes = Array.isArray(dto.missing_scopes)
    ? dto.missing_scopes
    : missingSleepScope
      ? ['sleep']
      : []
  return {
    hasServerClient: dto.has_server_client,
    hasUserClient: dto.has_user_client,
    redirectUri: dto.redirect_uri,
    scopes: dto.scopes,
    missingSleepScope: missingSleepScope || missingScopes.includes('sleep'),
    missingScopes,
    syncActivities: dto.sync_activities ?? true,
    syncHealth: dto.sync_health ?? true,
  }
}

/**
 * Updates the user's automatic background sync preferences for Google Health.
 */
export async function updateGoogleHealthSyncSettings(
  input: GoogleHealthSyncSettings,
): Promise<GoogleHealthSyncSettings> {
  const dto = await apiFetch<GoogleHealthSyncSettingsDto>('/google-health/sync-settings', {
    method: 'PUT',
    body: JSON.stringify({
      sync_activities: input.syncActivities,
      sync_health: input.syncHealth,
    }),
  })
  return {
    syncActivities: dto.sync_activities,
    syncHealth: dto.sync_health,
  }
}

/**
 * Stores or clears the user's per-user Google Health OAuth client credentials.
 */
export async function setGoogleHealthClient(
  input: GoogleHealthClientInput | null,
): Promise<void> {
  await apiFetch('/google-health/client', {
    method: 'PUT',
    body: JSON.stringify({
      client_id: input ? input.clientId : null,
      client_secret: input ? input.clientSecret : null,
    }),
    responseType: 'void',
  })
}

/**
 * Generates a CSRF state on the server and returns the Google OAuth2 consent URL.
 */
export async function authorizeGoogleHealth(): Promise<GoogleHealthAuthorizeResult> {
  const dto = await apiFetch<GoogleHealthAuthorizeDto>('/google-health/authorize', {
    method: 'POST',
  })
  return {
    authorizationUrl: dto.authorization_url,
    state: dto.state,
  }
}

/**
 * Completes the Google Health link by exchanging the OAuth `code` for tokens.
 */
export async function completeGoogleHealthLink(state: string, code: string): Promise<void> {
  await apiFetch(
    `/google-health/link?state=${encodeURIComponent(state)}&code=${encodeURIComponent(code)}`,
    {
      method: 'PUT',
      responseType: 'void',
    },
  )
}

/**
 * Queues a background import of Google Health activities in the given date window.
 */
export async function retrieveGoogleHealthActivities(range: DateRange): Promise<void> {
  await apiFetch(
    `/google-health/activities?start_date=${encodeURIComponent(range.startDate)}&end_date=${encodeURIComponent(range.endDate)}`,
    { responseType: 'void' },
  )
}

/**
 * Queues a background import of Google Health daily health metrics in the given date window.
 */
export async function retrieveGoogleHealthHealth(range: DateRange): Promise<void> {
  await apiFetch(
    `/google-health/health?start_date=${encodeURIComponent(range.startDate)}&end_date=${encodeURIComponent(range.endDate)}`,
    { responseType: 'void' },
  )
}

/**
 * Disconnects the user's Google Health account.
 */
export async function unlinkGoogleHealth(): Promise<void> {
  await apiFetch('/google-health/unlink', { method: 'DELETE', responseType: 'void' })
}
