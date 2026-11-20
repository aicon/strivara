import { beforeEach, describe, expect, it } from 'vitest'

import { getApiBaseUrl, getBackendAssetUrl, isSponsorUrlDisabled } from '@/services/runtime'

describe('runtime backend configuration', () => {
  beforeEach(() => {
    window.env = undefined
  })

  it('uses STRIVARA_HOST from env.js for API calls', () => {
    window.env = { STRIVARA_HOST: 'https://strivara.example.test/' }

    expect(getApiBaseUrl()).toBe('https://strivara.example.test/api/v1')
  })

  it('uses STRIVARA_HOST from env.js for backend assets', () => {
    window.env = { STRIVARA_HOST: 'https://strivara.example.test' }

    expect(getBackendAssetUrl('/server_images/login.png')).toBe(
      'https://strivara.example.test/server_images/login.png',
    )
  })

  it('returns an already-absolute asset URL unchanged', () => {
    // Object storage hands back presigned absolute URLs; prefixing the backend
    // host would corrupt them.
    window.env = { STRIVARA_HOST: 'https://strivara.example.test' }

    expect(getBackendAssetUrl('https://cdn.test/activity_media/5_a.jpg?sig=x')).toBe(
      'https://cdn.test/activity_media/5_a.jpg?sig=x',
    )
  })

  it('hides the sponsor link only for clear true values', () => {
    expect(isSponsorUrlDisabled()).toBe(false)

    window.env = { DISABLE_SPONZOR_URL: 'true' }
    expect(isSponsorUrlDisabled()).toBe(true)

    window.env = { DISABLE_SPONZOR_URL: 'false' }
    expect(isSponsorUrlDisabled()).toBe(false)
  })
})
