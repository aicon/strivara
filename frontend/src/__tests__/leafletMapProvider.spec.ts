import { describe, expect, it } from 'vitest'

import { setMapProvider, useMapProvider } from '@/composables/useMapProvider'
import {
  boundsOf,
  createLeafletMapProvider,
  toLatLngs,
  toPolylineLatLngs,
} from '@/providers/leafletMapProvider'

describe('toLatLngs', () => {
  it('converts geo points to [lat, lng] tuples preserving order', () => {
    expect(
      toLatLngs([
        { lat: 1, lng: 2 },
        { lat: 3, lng: 4 },
      ]),
    ).toEqual([
      [1, 2],
      [3, 4],
    ])
  })

  it('returns an empty array when there are no points', () => {
    expect(toLatLngs([])).toEqual([])
  })
})

describe('toPolylineLatLngs', () => {
  it('returns flat tuples for legacy single-segment tracks', () => {
    expect(
      toPolylineLatLngs({
        points: [
          { lat: 1, lng: 2 },
          { lat: 3, lng: 4 },
        ],
      }),
    ).toEqual([
      [1, 2],
      [3, 4],
    ])
  })

  it('returns MultiPolyline tuples when multiple segments are present', () => {
    const seg0 = [
      { lat: 1, lng: 2 },
      { lat: 1.1, lng: 2.1 },
    ]
    const seg1 = [
      { lat: 5, lng: 6 },
      { lat: 5.1, lng: 6.1 },
    ]
    expect(
      toPolylineLatLngs({
        points: [...seg0, ...seg1],
        segments: [seg0, seg1],
      }),
    ).toEqual([
      [
        [1, 2],
        [1.1, 2.1],
      ],
      [
        [5, 6],
        [5.1, 6.1],
      ],
    ])
  })

  it('excludes orphan 1-point segments instead of falling back to flat points', () => {
    const orphan = [{ lat: 0, lng: 0 }]
    const valid = [
      { lat: 5, lng: 6 },
      { lat: 5.1, lng: 6.1 },
    ]
    expect(
      toPolylineLatLngs({
        points: [...orphan, ...valid],
        segments: [orphan, valid],
      }),
    ).toEqual([
      [5, 6],
      [5.1, 6.1],
    ])
  })
})

describe('boundsOf', () => {
  it('returns null for an empty track', () => {
    expect(boundsOf({ points: [] })).toBeNull()
  })

  it('returns a degenerate box for a single point', () => {
    expect(boundsOf({ points: [{ lat: 10, lng: 20 }] })).toEqual([
      [10, 20],
      [10, 20],
    ])
  })

  it('spans the min/max latitude and longitude of all points', () => {
    expect(
      boundsOf({
        points: [
          { lat: 10, lng: -5 },
          { lat: -2, lng: 30 },
          { lat: 4, lng: 12 },
        ],
      }),
    ).toEqual([
      [-2, -5],
      [10, 30],
    ])
  })

  it('includes start and finish markers when computing bounds', () => {
    expect(
      boundsOf({
        points: [{ lat: 0, lng: 0 }],
        start: { lat: 50, lng: 60 },
        finish: { lat: -10, lng: -20 },
      }),
    ).toEqual([
      [-10, -20],
      [50, 60],
    ])
  })
})

describe('createLeafletMapProvider', () => {
  it('names the provider and registers as available behind the seam', () => {
    const provider = createLeafletMapProvider()
    expect(provider.name).toBe('leaflet')

    setMapProvider(provider)
    const { provider: active, isAvailable } = useMapProvider()
    expect(active.name).toBe('leaflet')
    expect(isAvailable).toBe(true)
  })
})
