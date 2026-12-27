import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'

import ActivityDetailHeader from '@/features/activities/components/ActivityDetailHeader.vue'
import i18n from '@/i18n'

import { makeActivity } from './fixtures/activity'

const stub = { template: '<div />' }

function mountHeader(overrides: Parameters<typeof makeActivity>[0], currentUserId: number | null) {
  return mount(ActivityDetailHeader, {
    props: { activity: makeActivity(overrides), units: 'metric', currentUserId },
    global: {
      plugins: [i18n],
      stubs: {
        ActivityActionsMenu: stub,
        ActivityGearCard: stub,
        ActivityWeatherRow: stub,
        SafeHtml: stub,
        UserAvatar: stub,
      },
    },
  })
}

describe('ActivityDetailHeader Google Health source badge', () => {
  it('shows a non-clickable badge for the owner of a Google Health activity', () => {
    const wrapper = mountHeader({ googleHealthActivityId: 'gh-1', userId: 7 }, 7)

    const badge = wrapper.find('[data-testid="google-health-source"]')
    expect(badge.exists()).toBe(true)
    expect(badge.element.tagName).not.toBe('A')
    expect(badge.attributes('title')).toBeTruthy()
  })

  it('hides the badge when the activity has no Google Health id', () => {
    const wrapper = mountHeader({ googleHealthActivityId: null, userId: 7 }, 7)

    expect(wrapper.find('[data-testid="google-health-source"]').exists()).toBe(false)
  })

  it('hides the badge from non-owners', () => {
    const wrapper = mountHeader({ googleHealthActivityId: 'gh-1', userId: 7 }, 99)

    expect(wrapper.find('[data-testid="google-health-source"]').exists()).toBe(false)
  })
})
