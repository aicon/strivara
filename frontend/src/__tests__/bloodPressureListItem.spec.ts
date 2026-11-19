import { describe, expect, it } from 'vitest'

import { mount } from '@vue/test-utils'

import type { BloodPressureEntry } from '@/features/health/types'

import HealthBloodPressureListItem from '@/features/health/components/HealthBloodPressureListItem.vue'
import i18n from '@/i18n'
import { formatBloodPressureWhen } from '@/features/health/utils/healthFormat'

function entry(overrides: Partial<BloodPressureEntry> = {}): BloodPressureEntry {
  return {
    id: 1,
    userId: 1,
    measuredAt: '2026-11-01T09:08:00',
    systolic: 111,
    diastolic: 59,
    pulse: 57,
    weightKg: 106,
    arrhythmia: false,
    source: 'omrolog',
    externalId: 'a',
    category: 'low',
    ...overrides,
  }
}

describe('formatBloodPressureWhen', () => {
  it('uses the phone day label and marks Sunday', () => {
    const sunday = formatBloodPressureWhen('2026-11-01T09:08:00', 'hu')
    const tuesday = formatBloodPressureWhen('2026-11-03T08:13:00', 'hu')

    expect(sunday).toEqual({ label: 'V, 11.01 09:08', sunday: true })
    expect(tuesday).toEqual({ label: 'K, 11.03 08:13', sunday: false })
  })
})

describe('HealthBloodPressureListItem', () => {
  it('shows the coloured reading, pulse and weight, and opens edit from the row', async () => {
    const wrapper = mount(HealthBloodPressureListItem, {
      props: { entry: entry(), units: 'metric' },
      global: { plugins: [i18n] },
    })

    expect(wrapper.text()).toContain('111/59')
    expect(wrapper.text()).toContain('57')
    expect(wrapper.text()).toContain('106 kg')
    expect(wrapper.get('[class*="text-bp-sys"]').text()).toContain('11.01')

    await wrapper.get('button').trigger('click')
    expect(wrapper.emitted('edit')?.[0]?.[0]).toMatchObject({ id: 1 })
  })

  it('uses the high badge and the arrhythmia icon', () => {
    const wrapper = mount(HealthBloodPressureListItem, {
      props: {
        entry: entry({
          measuredAt: '2026-11-03T14:12:00',
          systolic: 154,
          diastolic: 92,
          pulse: 72,
          weightKg: 106.5,
          arrhythmia: true,
          category: 'high',
        }),
        units: 'metric',
      },
      global: { plugins: [i18n] },
    })

    expect(wrapper.get('[class*="bg-bp-sys"]').text()).toBe('154/92')
    expect(wrapper.text()).toContain('106.5 kg')
    expect(wrapper.find('.text-bp-arrhythmia').exists()).toBe(true)
  })
})
