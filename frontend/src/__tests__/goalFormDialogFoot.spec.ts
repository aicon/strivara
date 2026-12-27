import { describe, expect, it, vi } from "vitest"
import { mount } from "@vue/test-utils"
import { QueryClient, VueQueryPlugin } from "@tanstack/vue-query"
import { createPinia, setActivePinia } from "pinia"
import GoalFormDialog from "@/features/goals/components/GoalFormDialog.vue"
import i18n from "@/i18n"

vi.mock("@/features/goals/composables/useGoals", () => ({
  useCreateGoalMutation: () => ({
    mutateAsync: vi.fn<() => Promise<void>>(),
    isPending: { value: false },
  }),
  useUpdateGoalMutation: () => ({
    mutateAsync: vi.fn<() => Promise<void>>(),
    isPending: { value: false },
  }),
}))

describe("GoalFormDialog", () => {
  it("mounts closed without throwing", () => {
    setActivePinia(createPinia())
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    expect(() =>
      mount(GoalFormDialog, {
        props: { open: false, units: "metric", goal: null },
        global: { plugins: [i18n, [VueQueryPlugin, { queryClient: client }]] },
      }),
    ).not.toThrow()
  })

  it("mounts for editing a foot steps goal", () => {
    setActivePinia(createPinia())
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const passthrough = { template: '<div><slot /></div>' }
    const wrapper = mount(GoalFormDialog, {
      props: {
        open: true,
        units: "metric",
        goal: {
          id: 2,
          userId: 1,
          interval: "daily",
          activityType: "foot",
          goalType: "steps",
          calories: null,
          activitiesNumber: null,
          distanceMeters: null,
          elevationMeters: null,
          durationSeconds: null,
          steps: 4000,
        },
      },
      global: {
        plugins: [i18n, [VueQueryPlugin, { queryClient: client }]],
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
    expect(wrapper.text()).toMatch(/Steps|Lépések|4000/)
  })
})
