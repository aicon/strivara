import type { GeoPoint } from '@/composables/useMapProvider'

/** Whether a timestamp series is finite and spans a positive interval. */
function usableTimes(timesMs: readonly number[] | null | undefined): timesMs is readonly number[] {
  if (!timesMs || timesMs.length < 2) {
    return false
  }
  const first = timesMs[0]
  const last = timesMs[timesMs.length - 1]
  if (
    first == null ||
    last == null ||
    !Number.isFinite(first) ||
    !Number.isFinite(last) ||
    last <= first
  ) {
    return false
  }
  for (const time of timesMs) {
    if (!Number.isFinite(time)) {
      return false
    }
  }
  return true
}

/**
 * Sample index for a position along a series. `0` is the first sample and `1`
 * is the last. Charts share this fraction because each x-axis spreads its own
 * samples evenly across the activity.
 *
 * @param length - Number of samples.
 * @param fraction - Position from 0 to 1.
 * @returns A clamped index.
 */
export function indexAtFraction(length: number, fraction: number): number {
  if (length <= 1) {
    return 0
  }
  const clamped = Math.min(1, Math.max(0, fraction))
  return Math.round(clamped * (length - 1))
}

/**
 * Interpolated timestamp (epoch ms) at a sample-index fraction `0–1`.
 *
 * @param timesMs - Ordered epoch milliseconds per sample.
 * @param fraction - Position from 0 to 1.
 */
export function timeAtFraction(timesMs: readonly number[], fraction: number): number | null {
  if (!usableTimes(timesMs)) {
    return null
  }
  const clamped = Math.min(1, Math.max(0, fraction))
  const floatIndex = clamped * (timesMs.length - 1)
  const index = Math.min(timesMs.length - 2, Math.floor(floatIndex))
  const mix = floatIndex - index
  const a = timesMs[index]!
  const b = timesMs[index + 1]!
  return a + (b - a) * mix
}

/**
 * Sample-index fraction `0–1` corresponding to `targetTimeMs` via binary search
 * over an ascending `timesMs` series.
 *
 * @param timesMs - Ordered epoch milliseconds per sample.
 * @param targetTimeMs - Timestamp to locate.
 */
export function fractionAtTime(timesMs: readonly number[], targetTimeMs: number): number {
  if (timesMs.length <= 1) {
    return 0
  }
  const first = timesMs[0]!
  const last = timesMs[timesMs.length - 1]!
  if (targetTimeMs <= first) {
    return 0
  }
  if (targetTimeMs >= last) {
    return 1
  }
  let low = 0
  let high = timesMs.length - 1
  while (low < high) {
    const mid = Math.ceil((low + high) / 2)
    if (timesMs[mid]! <= targetTimeMs) {
      low = mid
    } else {
      high = mid - 1
    }
  }
  const t0 = timesMs[low]!
  const t1 = timesMs[low + 1]
  if (t1 == null || t1 <= t0) {
    return low / (timesMs.length - 1)
  }
  const mix = (targetTimeMs - t0) / (t1 - t0)
  return (low + mix) / (timesMs.length - 1)
}

/**
 * Maps a scrub fraction from a source stream to a target stream by timestamp
 * when both streams carry valid `timesMs` clocks, falling back to the raw
 * index fraction otherwise. Keeps chart and map cursors aligned when streams
 * have different sample counts (e.g. BLE HR recorded during GPS pauses).
 *
 * @param fraction - Scrub position `0–1` on the source stream.
 * @param sourceTimesMs - Clock of the stream that originated the scrub.
 * @param targetTimesMs - Clock of the stream being updated.
 */
export function mapFractionByTime(
  fraction: number,
  sourceTimesMs: readonly number[] | null | undefined,
  targetTimesMs: readonly number[] | null | undefined,
): number {
  if (sourceTimesMs === targetTimesMs || !usableTimes(sourceTimesMs) || !usableTimes(targetTimesMs)) {
    return fraction
  }
  const time = timeAtFraction(sourceTimesMs, fraction)
  if (time === null) {
    return fraction
  }
  return fractionAtTime(targetTimesMs, time)
}

/**
 * GPS point at the same position the charts use, aligned by timestamp when
 * both `sourceTimesMs` and `targetTimesMs` are available.
 *
 * @param points - Ordered route points.
 * @param fraction - Position from 0 to 1.
 * @param targetTimesMs - Optional GPS track clock.
 * @param sourceTimesMs - Optional originating stream clock.
 * @returns The point, or `null` when the route is empty.
 */
export function pointAtFraction(
  points: readonly GeoPoint[],
  fraction: number,
  targetTimesMs?: readonly number[] | null,
  sourceTimesMs?: readonly number[] | null,
): GeoPoint | null {
  const mapped = mapFractionByTime(fraction, sourceTimesMs, targetTimesMs)
  return points[indexAtFraction(points.length, mapped)] ?? null
}

/**
 * Index of the route point closest to a map coordinate.
 *
 * Compares squared degrees. A walk or ride is small enough that this matches
 * the nearest vertex without a geodesic calculation on every move.
 *
 * @param points - Ordered route points.
 * @param lat - Latitude under the pointer.
 * @param lng - Longitude under the pointer.
 * @returns The closest index, or 0 when the route is empty.
 */
export function nearestTrackIndex(points: readonly GeoPoint[], lat: number, lng: number): number {
  let best = 0
  let bestDistance = Infinity
  for (let index = 0; index < points.length; index += 1) {
    const point = points[index]
    if (!point) {
      continue
    }
    const dLat = point.lat - lat
    const dLng = point.lng - lng
    const distance = dLat * dLat + dLng * dLng
    if (distance < bestDistance) {
      bestDistance = distance
      best = index
    }
  }
  return best
}
