import { describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import HealthBloodPressureFormDialog from '@/features/health/components/HealthBloodPressureFormDialog.vue'

vi.mock('@/services/http', () => {
  class HttpError extends Error {
    constructor(
      public status: number,
      message?: string,
    ) {
      super(message)
    }
  }
  return { apiFetch: vi.fn<typeof apiFetch>(), HttpError }
})

const passthrough = { template: '<div><slot /></div>' }

function mountDialog() {
  return mount(HealthBloodPressureFormDialog, {
    props: { open: true, units: 'metric' },
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
      stubs: {
        Dialog: passthrough,
        DialogContent: passthrough,
        DialogHeader: passthrough,
        DialogTitle: passthrough,
        DialogDescription: passthrough,
        DialogFooter: passthrough,
      },
    },
  })
}

describe('HealthBloodPressureFormDialog number inputs', () => {
  it('keeps the form mounted while each number field is typed, then submits', async () => {
    // Regression: `<input type="number">` + `v-model` yields a `number`.
    // `isValid` runs every validator on each keystroke, and `value.trim()`
    // on that number replaced the whole health section with the error boundary.
    vi.mocked(apiFetch).mockResolvedValue({
      id: 1,
      user_id: 1,
      measured_at: '2026-11-19T12:00:00Z',
      systolic: 135,
      diastolic: 87,
      pulse: 72,
      weight_kg: 75.5,
      arrhythmia: false,
      source: 'manual',
      external_id: null,
      category: 'high',
    })

    const wrapper = mountDialog()
    const numbers = wrapper.findAll('input[type="number"]')

    await numbers[0]!.setValue('135')
    await numbers[0]!.trigger('blur')
    await numbers[1]!.setValue('87')
    await numbers[1]!.trigger('blur')
    await numbers[2]!.setValue('72')
    await numbers[2]!.trigger('blur')
    await numbers[3]!.setValue('75.5')
    await numbers[3]!.trigger('blur')

    expect(wrapper.find('form').exists()).toBe(true)

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(apiFetch).toHaveBeenCalledTimes(1)
    const [path, init] = vi.mocked(apiFetch).mock.calls[0]!
    expect(path).toBe('/health/blood-pressure')
    expect(JSON.parse(String(init?.body))).toMatchObject({
      systolic: 135,
      diastolic: 87,
      pulse: 72,
      weight_kg: 75.5,
      arrhythmia: false,
    })
  })
})
