import type { Schemas } from '@/types'

/** Strava client-credentials body (snake_case wire shape). */
export type StravaClientDto = Schemas['StravaClient']

/** Garmin Connect login body. */
export type GarminLoginDto = Schemas['GarminLogin']

/** Garmin Connect MFA-code body. */
export type GarminMfaDto = Schemas['modules__garmin__schema__MFARequest']

/** The clean credentials the Strava connect dialog collects. */
export interface StravaClientInput {
  clientId: number
  clientSecret: string
}

/** Per-user OAuth client credentials collected in the Google Health connect dialog. */
export interface GoogleHealthClientInput {
  clientId: string
  clientSecret: string
}

/** Per-user automatic Google Health background sync preferences. */
export interface GoogleHealthSyncSettings {
  syncActivities: boolean
  syncHealth: boolean
}

/** Server-provided configuration for connecting Google Health. */
export interface GoogleHealthConfig {
  hasServerClient: boolean
  hasUserClient: boolean
  redirectUri: string
  scopes: string[]
  missingSleepScope?: boolean
  missingScopes?: string[]
  syncActivities?: boolean
  syncHealth?: boolean
}

/** Result of requesting a Google Health OAuth2 authorization URL. */
export interface GoogleHealthAuthorizeResult {
  authorizationUrl: string
  state: string
}

/** The clean credentials the Garmin Connect login dialog collects. */
export interface GarminLoginInput {
  username: string
  password: string
  /** Whether to authenticate against Garmin's China region (connect.garmin.cn). */
  isCn: boolean
}

/** An inclusive start/end date window, each formatted `YYYY-MM-DD`. */
export interface DateRange {
  startDate: string
  endDate: string
}
