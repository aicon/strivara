import { defineComponent, h, type Component } from 'vue'

import badminton from '@/assets/activity-icons/badminton.svg?raw'
import cycling from '@/assets/activity-icons/cycling.svg?raw'
import hiit from '@/assets/activity-icons/hiit.svg?raw'
import hiking from '@/assets/activity-icons/hiking.svg?raw'
import jumpRope from '@/assets/activity-icons/jump_rope.svg?raw'
import other from '@/assets/activity-icons/other.svg?raw'
import rowing from '@/assets/activity-icons/rowing.svg?raw'
import running from '@/assets/activity-icons/running.svg?raw'
import sailing from '@/assets/activity-icons/sailing.svg?raw'
import skating from '@/assets/activity-icons/skating.svg?raw'
import skiing from '@/assets/activity-icons/skiing.svg?raw'
import snowshoeing from '@/assets/activity-icons/snowshoeing.svg?raw'
import soccer from '@/assets/activity-icons/soccer.svg?raw'
import strengthTraining from '@/assets/activity-icons/strength_training.svg?raw'
import surfing from '@/assets/activity-icons/surfing.svg?raw'
import swimming from '@/assets/activity-icons/swimming.svg?raw'
import tennis from '@/assets/activity-icons/tennis.svg?raw'
import walking from '@/assets/activity-icons/walking.svg?raw'
import yoga from '@/assets/activity-icons/yoga.svg?raw'

/**
 * Turns one local SVG into a component that inherits `currentColor` and the
 * caller's `class` (size and badge colour).
 */
function activityGlyph(source: string, name: string): Component {
  const viewBox = /viewBox="([^"]+)"/.exec(source)?.[1] ?? '0 0 24 24'
  const inner = source.replace(/^[\s\S]*?<svg[^>]*>/, '').replace(/<\/svg>\s*$/, '')
  return defineComponent({
    name: `ActivityGlyph${name}`,
    inheritAttrs: false,
    setup(_, { attrs }) {
      return () =>
        h('svg', {
          xmlns: 'http://www.w3.org/2000/svg',
          viewBox,
          fill: 'currentColor',
          'aria-hidden': 'true',
          ...attrs,
          innerHTML: inner,
        })
    },
  })
}

/** The activity icons the UI actually renders. */
export const ACTIVITY_GLYPH = {
  badminton: activityGlyph(badminton, 'Badminton'),
  cycling: activityGlyph(cycling, 'Cycling'),
  hiit: activityGlyph(hiit, 'Hiit'),
  hiking: activityGlyph(hiking, 'Hiking'),
  jump_rope: activityGlyph(jumpRope, 'JumpRope'),
  other: activityGlyph(other, 'Other'),
  rowing: activityGlyph(rowing, 'Rowing'),
  running: activityGlyph(running, 'Running'),
  sailing: activityGlyph(sailing, 'Sailing'),
  skating: activityGlyph(skating, 'Skating'),
  skiing: activityGlyph(skiing, 'Skiing'),
  snowshoeing: activityGlyph(snowshoeing, 'Snowshoeing'),
  soccer: activityGlyph(soccer, 'Soccer'),
  strength_training: activityGlyph(strengthTraining, 'StrengthTraining'),
  surfing: activityGlyph(surfing, 'Surfing'),
  swimming: activityGlyph(swimming, 'Swimming'),
  tennis: activityGlyph(tennis, 'Tennis'),
  walking: activityGlyph(walking, 'Walking'),
  yoga: activityGlyph(yoga, 'Yoga'),
} as const

/** File stem of a bundled Garmin activity icon. */
export type ActivityGlyphName = keyof typeof ACTIVITY_GLYPH
