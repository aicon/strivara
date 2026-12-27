import { describe, expect, it } from 'vitest'

import {
  chasePose,
  cumulativeDistances,
  cumulativeSegmentedDistances,
  distanceAlongFraction,
  lookAheadBearing,
  metersBetween,
  speedMpsAtFraction,
  splitSegmentedRouteAtDistance,
} from '@/features/activities/utils/course'
import { replayStep, smoothFrameDelta } from '@/features/activities/utils/replay'

const times = [0, 1_000, 3_000]

describe('replayStep', () => {
  it('follows recorded time at 1×', () => {
    expect(
      replayStep({ elapsedMs: 1_000, speed: 1, length: 3, timesMs: times, startFraction: 0 }),
    ).toEqual({ fraction: 0.5, done: false })
  })

  it('interpolates between samples instead of sitting on a vertex', () => {
    expect(
      replayStep({ elapsedMs: 500, speed: 1, length: 3, timesMs: times, startFraction: 0 }),
    ).toEqual({ fraction: 0.25, done: false })
    expect(
      replayStep({ elapsedMs: 2_000, speed: 1, length: 3, timesMs: times, startFraction: 0 }),
    ).toEqual({ fraction: 0.75, done: false })
  })

  it('scales recorded time by the speed', () => {
    expect(
      replayStep({ elapsedMs: 1_000, speed: 2, length: 3, timesMs: times, startFraction: 0 }),
    ).toEqual({ fraction: 0.75, done: false })
    expect(
      replayStep({ elapsedMs: 1_500, speed: 2, length: 3, timesMs: times, startFraction: 0 }),
    ).toEqual({ fraction: 1, done: true })
  })

  it('continues from the current sample', () => {
    expect(
      replayStep({ elapsedMs: 2_000, speed: 1, length: 3, timesMs: times, startFraction: 0.5 }),
    ).toEqual({ fraction: 1, done: true })
  })

  it('walks samples evenly when timestamps are missing', () => {
    expect(
      replayStep({ elapsedMs: 2_000, speed: 1, length: 5, timesMs: null, startFraction: 0 }),
    ).toEqual({
      fraction: 0.5,
      done: false,
    })
    expect(
      replayStep({ elapsedMs: 1_000, speed: 2, length: 5, timesMs: null, startFraction: 0 }),
    ).toEqual({
      fraction: 0.5,
      done: false,
    })
    expect(
      replayStep({ elapsedMs: 4_000, speed: 1, length: 5, timesMs: null, startFraction: 0 }),
    ).toEqual({
      fraction: 1,
      done: true,
    })
  })

  it('blends a jittery RAF interval', () => {
    const previous = 1 / 60
    const next = smoothFrameDelta(previous, 0.019)
    expect(next).toBeGreaterThan(previous)
    expect(next).toBeLessThan(0.019)
    expect(smoothFrameDelta(previous, 1)).toBeCloseTo(previous * 0.8 + 0.05 * 0.2, 5)
  })

  it('uses even spacing when a timestamp is missing', () => {
    expect(
      replayStep({
        elapsedMs: 1_000,
        speed: 1,
        length: 3,
        timesMs: [0, Number.NaN, 2_000],
        startFraction: 0,
      }),
    ).toEqual({ fraction: 0.5, done: false })
  })
})

describe('splitSegmentedRouteAtDistance', () => {
  const seg0 = [
    { lat: 0, lng: 0 },
    { lat: 0, lng: 0.001 },
    { lat: 0, lng: 0.002 },
  ]
  const seg1 = [
    { lat: 0, lng: 0.01 },
    { lat: 0, lng: 0.011 },
    { lat: 0, lng: 0.012 },
  ]
  const flat = [...seg0, ...seg1]

  it('splits multi-segment tracks into separate MultiLineString parts without bridging gaps', () => {
    const lengths = cumulativeDistances(flat)
    // Cursor mid-way through segment 0
    const midSeg0 = splitSegmentedRouteAtDistance(flat, lengths, lengths[1]!, [seg0, seg1])
    expect(midSeg0.traveled).toHaveLength(1)
    expect(midSeg0.remaining).toHaveLength(2)
    expect(midSeg0.remaining[1]).toEqual(seg1)

    // Cursor inside segment 1: segment 0 is completely traveled, segment 1 is split
    const midSeg1 = splitSegmentedRouteAtDistance(flat, lengths, lengths[4]!, [seg0, seg1])
    expect(midSeg1.traveled).toHaveLength(2)
    expect(midSeg1.traveled[0]).toEqual(seg0)
    expect(midSeg1.remaining).toHaveLength(1)
  })

  it('falls back to a single line when segments are omitted (legacy tracks)', () => {
    const lengths = cumulativeDistances(seg0)
    const split = splitSegmentedRouteAtDistance(seg0, lengths, lengths[1]!)
    expect(split.traveled).toHaveLength(1)
    expect(split.remaining).toHaveLength(1)
  })
})

describe('segmented replay distance, pose, look-ahead, and speed across a 1000 m pause jump', () => {
  // ~111 m per 0.001 deg longitude at the equator.
  // seg0 runs east ~222 m; then a ~1000 m pause jump (0.009 deg) to seg1, which runs north ~222 m.
  const seg0 = [
    { lat: 0, lng: 0 },
    { lat: 0, lng: 0.001 },
    { lat: 0, lng: 0.002 },
  ]
  const seg1 = [
    { lat: 0, lng: 0.011 },
    { lat: 0.001, lng: 0.011 },
    { lat: 0.002, lng: 0.011 },
  ]
  const flat = [...seg0, ...seg1]
  const segments = [seg0, seg1]

  it('adds 0 m across segment boundaries and keeps puck and camera on the route around fraction 0.5', () => {
    const lengths = cumulativeSegmentedDistances(flat, segments)
    // Segment boundary: seg0 end (index 2) and seg1 start (index 3) share the same cumulative distance.
    expect(lengths[3]).toBe(lengths[2])
    expect(lengths[lengths.length - 1]!).toBeLessThan(500)

    // Around fraction = 0.5 (the pause jump), the puck must stay on seg0 or seg1, never in the 1000 m gap.
    for (const fraction of [0.45, 0.5, 0.55]) {
      const pose = chasePose(flat, fraction, 90, true, lengths, segments)
      expect(pose).not.toBeNull()
      const onSeg0 = pose!.marker.lng <= 0.00201
      const onSeg1 = pose!.marker.lng >= 0.01099
      expect(onSeg0 || onSeg1).toBe(true)
    }

    // At fraction = 0.5, traveled is all of seg0 and remaining is all of seg1, matching chasePose.
    const dist = distanceAlongFraction(lengths, 0.5)
    const split = splitSegmentedRouteAtDistance(flat, lengths, dist, segments)
    expect(split.traveled).toEqual([seg0])
    expect(split.remaining).toEqual([seg1])
  })

  it('clamps lookAheadBearing to the active segment and never peers across a pause gap', () => {
    const lengths = cumulativeSegmentedDistances(flat, segments)
    // Near end of seg0 (heading east ~90°); seg1 is 1000 m away and heads north (~0°).
    const nearEnd = seg0[1]!
    const bearing = lookAheadBearing(flat, lengths, nearEnd, lengths[1]!, 0, 0, seg0.length)
    expect(bearing).toBeCloseTo(90, 0)
  })

  it('computes speedMpsAtFraction strictly within the active segment without counting the 1000 m jump', () => {
    // 10 s per ~111 m step (~11.1 m/s) inside each segment; 10 min pause between seg0 and seg1.
    const timesMs = [0, 10_000, 20_000, 620_000, 630_000, 640_000]
    const speedEndSeg0 = speedMpsAtFraction(flat, 2 / 5, timesMs, segments)
    const speedStartSeg1 = speedMpsAtFraction(flat, 3 / 5, timesMs, segments)
    const expectedMps = metersBetween(seg0[0]!, seg0[1]!) / 10
    expect(speedEndSeg0).toBeCloseTo(expectedMps, 1)
    expect(speedStartSeg1).toBeCloseTo(expectedMps, 1)
  })
})
