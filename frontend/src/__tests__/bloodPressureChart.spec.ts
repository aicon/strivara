import { describe, expect, it, vi } from 'vitest'

import { mount } from '@vue/test-utils'

import type { BloodPressureEntry } from '@/features/health/types'

import HealthBloodPressureChart from '@/features/health/components/HealthBloodPressureChart.vue'
import i18n from '@/i18n'

function entry(
  iso: string,
  systolic: number,
  diastolic: number,
  pulse: number,
  id: number,
): BloodPressureEntry {
  return {
    id,
    userId: 1,
    measuredAt: iso,
    systolic,
    diastolic,
    pulse,
    weightKg: null,
    arrhythmia: false,
    source: 'manual',
    externalId: null,
    category: 'normal',
  }
}

const bands = {
  lowSystolic: 95,
  elevatedSystolic: 140,
  highSystolic: 150,
  lowDiastolic: 65,
  elevatedDiastolic: 90,
  highDiastolic: 95,
}

describe('HealthBloodPressureChart', () => {
  it('numbers both axes and shows sys, dia and pulse beside the pointer', async () => {
    const wrapper = mount(HealthBloodPressureChart, {
      props: {
        bands,
        entries: [
          entry('2026-11-12T12:00:00', 137, 71, 53, 1),
          entry('2026-11-19T12:00:00', 152, 92, 55, 2),
        ],
      },
      global: { plugins: [i18n] },
    })

    expect(wrapper.get('[data-axis="y"]').text()).toContain('200')
    expect(wrapper.get('[data-axis="y"]').text()).not.toContain('mmHg')
    expect(wrapper.text()).toContain('mmHg')
    expect(wrapper.text()).toContain('40')
    expect(wrapper.text()).toContain('11.12')
    expect(wrapper.text()).toContain('11.19')
    expect(wrapper.text()).toContain('age 60 and over')

    const svg = wrapper.get('svg')
    vi.spyOn(svg.element, 'getBoundingClientRect').mockReturnValue({
      left: 0,
      width: 200,
      top: 0,
      height: 256,
      right: 200,
      bottom: 256,
      x: 0,
      y: 0,
      toJSON() {
        return {}
      },
    })
    svg.element.dispatchEvent(
      new PointerEvent('pointermove', { clientX: 0, clientY: 40, bubbles: true }),
    )
    await wrapper.vm.$nextTick()

    expect(wrapper.text()).toContain('SYS 137')
    expect(wrapper.text()).toContain('DIA 71')
    expect(wrapper.text()).toContain('Pulse 53')
  })
})
