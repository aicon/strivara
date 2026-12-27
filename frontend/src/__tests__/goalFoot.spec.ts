import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import GoalListItem from '@/features/goals/components/GoalListItem.vue'
import UserGoalResults from '@/features/home/components/UserGoalResults.vue'
import { mapGoal, mapGoalProgress } from '@/features/goals/services/goals'
import i18n from '@/i18n'

describe('steps foot goal rendering', () => {
  it('maps and renders a foot steps goal', () => {
    const goal = mapGoal({
      id: 1,
      user_id: 1,
      interval: 'daily',
      activity_type: 'foot',
      goal_type: 'steps',
      goal_steps: 4000,
    })
    expect(goal.activityType).toBe('foot')
    const wrapper = mount(GoalListItem, {
      props: { goal, units: 'metric' },
      global: { plugins: [i18n] },
    })
    expect(wrapper.text()).toMatch(/Steps|Lépések/)
    expect(wrapper.text()).toContain('4000')
  })

  it('maps progress and renders home card', () => {
    const progress = mapGoalProgress({
      goal_id: 1,
      interval: 'daily',
      activity_type: 'foot',
      goal_type: 'steps',
      start_date: '2026-11-20',
      end_date: '2026-11-20',
      percentage_completed: 0,
      total_steps: 0,
      goal_steps: 4000,
    })
    const wrapper = mount(UserGoalResults, {
      props: { goals: [progress], units: 'metric' },
      global: { plugins: [i18n] },
    })
    expect(wrapper.text()).toMatch(/Steps|Lépések/)
    expect(wrapper.text()).toContain('4000')
  })

  it('mapGoalProgress tolerates an unknown metric without throwing', () => {
    const progress = mapGoalProgress({
      goal_id: 1,
      interval: 'daily',
      activity_type: 'walk',
      goal_type: 'nope',
      start_date: '2026-11-20',
      end_date: '2026-11-20',
      percentage_completed: 0,
    } as unknown as Parameters<typeof mapGoalProgress>[0])
    expect(progress.total).toBe(0)
    expect(progress.target).toBeNull()
  })

  it('GoalListItem does not throw on an unknown activity type', () => {
    const goal = mapGoal({
      id: 1,
      user_id: 1,
      interval: 'daily',
      activity_type: 'walk',
      goal_type: 'distance',
      goal_distance: 1000,
    })
    goal.activityType = 'unknown' as unknown as typeof goal.activityType
    expect(() =>
      mount(GoalListItem, {
        props: { goal, units: 'metric' },
        global: { plugins: [i18n] },
      }),
    ).not.toThrow()
  })
})
