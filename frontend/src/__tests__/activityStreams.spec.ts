import { describe, expect, it } from 'vitest'

import type { ActivityStream } from '@/features/activities/types'

import {
  mapFractionByTime,
  pointAtFraction,
} from '@/features/activities/utils/scrub'
import {
  buildStreamChart,
  buildStreamCharts,
  extractTrack,
  extractTrackPoints,
  isMetricRelevantForType,
  layoutActivityChartPanels,
  METRIC_PRIVACY_FIELD,
} from '@/features/activities/utils/streams'

import { makeActivity } from './fixtures/activity'

/** Builds a stream fixture. */
function stream(streamType: number, waypoints: ActivityStream['waypoints']): ActivityStream {
  return { id: streamType, streamType, waypoints, hrZones: null }
}

describe('buildStreamChart', () => {
  it('builds a heart-rate line chart with formatting, zoom and stats', () => {
    const chart = buildStreamChart(
      stream(1, [{ hr: 120 }, { hr: 130 }]),
      makeActivity({ activityType: 1, distance: 10000 }),
      'metric',
    )
    expect(chart).not.toBeNull()
    expect(chart?.metric).toBe('hr')
    expect(chart?.titleKey).toBe('activities.streams.heartRate')
    expect(chart?.render.kind).toBe('line')
    expect(chart?.render.invertY).toBeFalsy()
    expect(chart?.render.zoom).toBe(true)
    expect(chart?.render.series[0]?.data).toEqual([120, 130])
    expect(chart?.render.valueFormat?.(120.6)).toBe('121 bpm')
    // Distance labels are evenly spaced across the total distance (10 km).
    expect(chart?.render.labels).toEqual(['0.0', '10.0'])
    expect(chart?.render.xUnit).toBe('km')
    // Aggregate stats are shown beneath the chart.
    expect(chart?.stats).toEqual([
      { labelKey: 'activities.metrics.avgHr', value: '150', unit: 'bpm' },
      { labelKey: 'activities.metrics.maxHr', value: '175', unit: 'bpm' },
    ])
  })

  it('falls back to time labels when the activity has no distance (e.g. strength)', () => {
    const chart = buildStreamChart(
      stream(1, [{ hr: 120 }, { hr: 140 }, { hr: 130 }]),
      makeActivity({ activityType: 19, distance: 0, totalTimerTime: null, totalElapsedTime: 600 }),
      'metric',
    )
    // Without distance the x-axis falls back to the activity duration; labels must be
    // non-empty and aligned to the sample count or the line never draws.
    expect(chart?.render.labels).toEqual(['00:00', '05:00', '10:00'])
    expect(chart?.render.xUnit).toBe('')
    expect(chart?.render.series[0]?.data).toEqual([120, 140, 130])
  })

  it('spans the time axis over the timer time, or elapsed time when the timer time is 0', () => {
    const hr = stream(1, [{ hr: 120 }, { hr: 140 }, { hr: 130 }])
    const timer = buildStreamChart(
      hr,
      makeActivity({ activityType: 19, distance: 0, totalTimerTime: 600, totalElapsedTime: 1200 }),
      'metric',
    )
    expect(timer?.render.labels).toEqual(['00:00', '05:00', '10:00'])

    const elapsed = buildStreamChart(
      hr,
      makeActivity({ activityType: 19, distance: 0, totalTimerTime: 0, totalElapsedTime: 1200 }),
      'metric',
    )
    expect(elapsed?.render.labels).toEqual(['00:00', '10:00', '20:00'])
  })

  it('adds elapsed time to the pace stats only when it differs from the timer time', () => {
    const paceStream = stream(6, [{ pace: 0.3 }])
    const withStops = buildStreamChart(
      paceStream,
      makeActivity({ activityType: 1, totalTimerTime: 3500, totalElapsedTime: 3600 }),
      'metric',
    )
    expect(withStops?.stats.map((stat) => stat.labelKey)).toEqual([
      'activities.metrics.avgPace',
      'activities.metrics.elapsedTime',
    ])
    expect(withStops?.stats[1]?.value).toBe('1:00:00')

    const noStops = buildStreamChart(
      paceStream,
      makeActivity({ activityType: 1, totalTimerTime: 3600, totalElapsedTime: 3600 }),
      'metric',
    )
    expect(noStops?.stats.map((stat) => stat.labelKey)).toEqual(['activities.metrics.avgPace'])
  })

  it('adds elapsed time to the speed stats when it differs from the timer time', () => {
    const chart = buildStreamChart(
      stream(5, [{ vel: 8 }]),
      makeActivity({
        activityType: 4,
        averageSpeed: 8,
        totalTimerTime: 3500,
        totalElapsedTime: 3600,
      }),
      'metric',
    )
    expect(chart?.stats.map((stat) => stat.labelKey)).toEqual([
      'activities.metrics.avgSpeed',
      'activities.metrics.elapsedTime',
    ])
  })

  it('falls back to sample indices when there is neither distance nor time', () => {
    const chart = buildStreamChart(
      stream(1, [{ hr: 120 }, { hr: 130 }]),
      makeActivity({
        activityType: 19,
        distance: 0,
        totalElapsedTime: null,
        totalTimerTime: null,
      }),
      'metric',
    )
    expect(chart?.render.labels).toEqual(['1', '2'])
  })

  it('renders elevation as a line (consistent fill) and converts to feet', () => {
    const metric = buildStreamChart(
      stream(4, [{ ele: 100 }, { ele: 200 }]),
      makeActivity({ activityType: 1, distance: 1000 }),
      'metric',
    )
    expect(metric?.render.kind).toBe('line')
    expect(metric?.render.series[0]?.data).toEqual([100, 200])
    // 100 m of relief keeps the automatic axis.
    expect(metric?.render.yMin).toBeUndefined()
    expect(metric?.render.yMax).toBeUndefined()

    const imperial = buildStreamChart(
      stream(4, [{ ele: 100 }]),
      makeActivity({ activityType: 1, distance: 1000 }),
      'imperial',
    )
    expect(imperial?.render.series[0]?.data[0]).toBeCloseTo(328.084)
  })

  it('pads a flat elevation axis to a round 50 m window and leaves other charts alone', () => {
    const flat = buildStreamChart(
      stream(4, [{ ele: 104 }, { ele: Number.NaN }, { ele: 122 }]),
      makeActivity({ activityType: 1, distance: 1000 }),
      'metric',
    )
    expect(flat?.render.yMin).toBe(90)
    expect(flat?.render.yMax).toBe(140)

    const nearSea = buildStreamChart(
      stream(4, [{ ele: 2 }, { ele: 10 }]),
      makeActivity({ activityType: 1, distance: 1000 }),
      'metric',
    )
    expect(nearSea?.render.yMin).toBe(0)
    expect(nearSea?.render.yMax).toBe(50)

    const belowSea = buildStreamChart(
      stream(4, [{ ele: -8 }, { ele: 4 }]),
      makeActivity({ activityType: 1, distance: 1000 }),
      'metric',
    )
    expect(belowSea?.render.yMin).toBe(-25)
    expect(belowSea?.render.yMax).toBe(25)

    const hill = buildStreamChart(
      stream(4, [{ ele: 100 }, { ele: 160 }]),
      makeActivity({ activityType: 1, distance: 1000 }),
      'metric',
    )
    expect(hill?.render.yMin).toBeUndefined()
    expect(hill?.render.yMax).toBeUndefined()

    const heart = buildStreamChart(
      stream(1, [{ hr: 120 }, { hr: 130 }]),
      makeActivity({ activityType: 1, distance: 1000 }),
      'metric',
    )
    expect(heart?.render.yMin).toBeUndefined()
    expect(heart?.render.yMax).toBeUndefined()
  })

  it('pads a flat elevation axis in feet without crossing zero', () => {
    const chart = buildStreamChart(
      stream(4, [{ ele: 1 }, { ele: 3 }]),
      makeActivity({ activityType: 1, distance: 1000 }),
      'imperial',
    )
    expect(chart?.render.yMin).toBe(0)
    expect(chart?.render.yMax).toBe(180)
  })

  it('plots pace on a normal (non-inverted) axis and drops outlier samples', () => {
    // 0.3 s/m → 300 s/km (kept); 2.0 s/m → 2000 s/km exceeds the 1200 s threshold.
    const chart = buildStreamChart(
      stream(6, [{ pace: 0.3 }, { pace: 2.0 }]),
      makeActivity({ activityType: 1, distance: 1000 }),
      'metric',
    )
    expect(chart?.metric).toBe('pace')
    expect(chart?.render.invertY).toBeFalsy()
    const data = chart?.render.series[0]?.data ?? []
    expect(data[0]).toBeCloseTo(300)
    expect(Number.isNaN(data[1])).toBe(true)
    expect(chart?.render.valueFormat?.(300)).toBe('5:00')
  })

  it('doubles running cadence to SPM', () => {
    const chart = buildStreamChart(
      stream(3, [{ cad: 85 }]),
      makeActivity({ activityType: 1 }),
      'metric',
    )
    expect(chart?.render.series[0]?.data).toEqual([170])
  })

  it('returns null for unknown stream types, empty or all-missing samples', () => {
    expect(buildStreamChart(stream(99, [{ hr: 100 }]), makeActivity(), 'metric')).toBeNull()
    expect(buildStreamChart(stream(1, []), makeActivity(), 'metric')).toBeNull()
    expect(buildStreamChart(stream(1, [{ hr: null }]), makeActivity(), 'metric')).toBeNull()
  })
})

describe('isMetricRelevantForType', () => {
  it('shows pace for running and speed for cycling', () => {
    expect(isMetricRelevantForType('pace', 1)).toBe(true)
    expect(isMetricRelevantForType('velocity', 1)).toBe(false)
    expect(isMetricRelevantForType('pace', 4)).toBe(false)
    expect(isMetricRelevantForType('velocity', 4)).toBe(true)
  })

  it('hides elevation for swimming but allows always-relevant metrics', () => {
    expect(isMetricRelevantForType('elevation', 8)).toBe(false)
    expect(isMetricRelevantForType('elevation', 1)).toBe(true)
    expect(isMetricRelevantForType('hr', 1)).toBe(true)
    expect(isMetricRelevantForType('temperature', 8)).toBe(true)
  })
})

describe('buildStreamCharts', () => {
  it('filters by visibility and type relevance, in display order (running)', () => {
    const streams = [
      stream(1, [{ hr: 120 }]),
      stream(4, [{ ele: 10 }]),
      stream(5, [{ vel: 5 }]),
      stream(6, [{ pace: 0.3 }]),
    ]
    // Running: velocity is not type-relevant; hr is hidden by the predicate.
    const charts = buildStreamCharts(
      streams,
      makeActivity({ activityType: 1 }),
      'metric',
      (metric) => metric !== 'hr',
    )
    expect(charts.map((chart) => chart.metric)).toEqual(['elevation', 'pace'])
  })

  it('shows speed (not pace) for cycling', () => {
    const streams = [stream(5, [{ vel: 8 }]), stream(6, [{ pace: 0.3 }])]
    const charts = buildStreamCharts(
      streams,
      makeActivity({ activityType: 4, averageSpeed: 8 }),
      'metric',
      () => true,
    )
    expect(charts.map((chart) => chart.metric)).toEqual(['velocity'])
  })
})

describe('layoutActivityChartPanels', () => {
  const zones = [{ zone: 1, percent: 4, hrRange: '< 78', timeSeconds: 10 }]

  it('orders HR, elevation, zones, then remaining metrics', () => {
    const charts = buildStreamCharts(
      [stream(1, [{ hr: 120 }]), stream(4, [{ ele: 10 }]), stream(6, [{ pace: 0.3 }])],
      makeActivity({ activityType: 1 }),
      'metric',
      () => true,
    )
    expect(layoutActivityChartPanels(charts, zones).map((panel) => panel.key)).toEqual([
      'hr',
      'elevation',
      'hr-zones',
      'pace',
    ])
  })

  it('places zones after HR when there is no elevation chart', () => {
    const charts = buildStreamCharts(
      [stream(1, [{ hr: 120 }]), stream(6, [{ pace: 0.3 }])],
      makeActivity({ activityType: 1 }),
      'metric',
      () => true,
    )
    expect(layoutActivityChartPanels(charts, zones).map((panel) => panel.key)).toEqual([
      'hr',
      'hr-zones',
      'pace',
    ])
  })
})

describe('extractTrackPoints', () => {
  it('extracts lat/lon coordinates from the GPS stream (lon → GeoPoint lng)', () => {
    const streams = [
      stream(1, [{ hr: 100 }]),
      stream(7, [
        { lat: 1, lon: 2 },
        { lat: 3, lon: 4 },
      ]),
    ]
    expect(extractTrackPoints(streams)).toEqual([
      { lat: 1, lng: 2 },
      { lat: 3, lng: 4 },
    ])
  })

  it('returns an empty array when no stream carries coordinates', () => {
    expect(extractTrackPoints([stream(1, [{ hr: 100 }])])).toEqual([])
  })

  it('keeps the GPS clock only when every point has a time', () => {
    const timed = stream(7, [
      { lat: 1, lon: 2, time: '2024-01-15T08:00:00Z' },
      { lat: 3, lon: 4, time: '2024-01-15T08:00:01Z' },
    ])
    expect(extractTrack([timed]).timesMs).toEqual([
      Date.parse('2024-01-15T08:00:00Z'),
      Date.parse('2024-01-15T08:00:01Z'),
    ])

    const partial = stream(7, [
      { lat: 1, lon: 2, time: '2024-01-15T08:00:00Z' },
      { lat: 3, lon: 4 },
    ])
    expect(extractTrack([partial]).timesMs).toBeNull()
  })

  it('groups multi-segment tracks by seg while preserving flat points and omits segments for legacy data', () => {
    const legacy = stream(7, [
      { lat: 1, lon: 2, time: '2024-01-15T08:00:00Z' },
      { lat: 1.01, lon: 2.01, time: '2024-01-15T08:00:10Z' },
    ])
    const legacyTrack = extractTrack([legacy])
    expect(legacyTrack.segments).toBeUndefined()
    expect(legacyTrack.points).toHaveLength(2)

    const segmented = stream(7, [
      { lat: 1, lon: 2, seg: 0, time: '2024-01-15T08:00:00Z' },
      { lat: 1.01, lon: 2.01, seg: 0, time: '2024-01-15T08:00:10Z' },
      { lat: 2, lon: 3, seg: 1, time: '2024-01-15T08:10:00Z' },
      { lat: 2.01, lon: 3.01, seg: 1, time: '2024-01-15T08:10:10Z' },
    ])
    const track = extractTrack([segmented])
    expect(track.points).toHaveLength(4)
    expect(track.timesMs).toHaveLength(4)
    expect(track.segments).toEqual([
      [
        { lat: 1, lng: 2 },
        { lat: 1.01, lng: 2.01 },
      ],
      [
        { lat: 2, lng: 3 },
        { lat: 2.01, lng: 3.01 },
      ],
    ])
  })
})

describe('METRIC_PRIVACY_FIELD', () => {
  it('maps metrics to their privacy flags and leaves temperature ungated', () => {
    expect(METRIC_PRIVACY_FIELD.hr).toBe('hideHr')
    expect(METRIC_PRIVACY_FIELD.velocity).toBe('hideSpeed')
    expect(METRIC_PRIVACY_FIELD.temperature).toBeNull()
  })
})

describe('time-based chart/map scrub synchronization', () => {
  it('maps fractions by timestamp when stream lengths differ (e.g. 300 HR samples vs 200 GPS points)', () => {
    const baseMs = Date.parse('2025-01-01T00:00:00Z')
    // 300 HR samples: 1 per second for 300 s (including 100 s pause in the middle)
    const hrTimesMs = Array.from({ length: 300 }, (_, i) => baseMs + i * 1000)
    // 200 GPS points: 100 before pause (0..99 s) + 100 after pause (200..299 s)
    const gpsTimesMs = [
      ...Array.from({ length: 100 }, (_, i) => baseMs + i * 1000),
      ...Array.from({ length: 100 }, (_, i) => baseMs + (200 + i) * 1000),
    ]
    const gpsPoints = gpsTimesMs.map((_, i) => ({ lat: 0, lng: i * 0.0001 }))

    // Hovering HR sample 75 (t = 75 s, fraction = 75 / 299) maps to GPS point 75 (not index 50).
    const hrFraction = 75 / 299
    const mappedGpsFraction = mapFractionByTime(hrFraction, hrTimesMs, gpsTimesMs)
    expect(mappedGpsFraction).toBeCloseTo(75 / 199, 5)
    expect(pointAtFraction(gpsPoints, hrFraction, gpsTimesMs, hrTimesMs)).toEqual(gpsPoints[75])

    // Reverse: hovering GPS point 150 (t = 250 s) maps to HR sample 250.
    const gpsFraction = 150 / 199
    expect(mapFractionByTime(gpsFraction, gpsTimesMs, hrTimesMs)).toBeCloseTo(250 / 299, 5)
  })

  it('falls back to raw index fraction when either stream lacks timesMs', () => {
    const times = [0, 1000, 2000]
    expect(mapFractionByTime(0.4, null, times)).toBe(0.4)
    expect(mapFractionByTime(0.4, times, null)).toBe(0.4)
    expect(mapFractionByTime(0.4, null, null)).toBe(0.4)
  })

  it('populates timesMs on StreamChart when every waypoint carries a valid timestamp', () => {
    const timed = buildStreamChart(
      stream(1, [
        { hr: 120, time: '2025-01-01T00:00:00Z' },
        { hr: 130, time: '2025-01-01T00:00:10Z' },
      ]),
      makeActivity({ activityType: 1, distance: 1000 }),
      'metric',
    )
    expect(timed?.timesMs).toEqual([
      Date.parse('2025-01-01T00:00:00Z'),
      Date.parse('2025-01-01T00:00:10Z'),
    ])

    const untimed = buildStreamChart(
      stream(1, [{ hr: 120 }, { hr: 130 }]),
      makeActivity({ activityType: 1, distance: 1000 }),
      'metric',
    )
    expect(untimed?.timesMs).toBeNull()
  })
})
