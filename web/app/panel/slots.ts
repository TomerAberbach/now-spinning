import type { IdleSlot } from '../api/answers.ts'

/** Every idle screen and what it shows, in the order the panel goes through
 * them */
export const SCREENS: Record<IdleSlot, { name: string; about: string }> = {
  listening: { name: `Listening`, about: `The days with a record on` },
  distance: {
    name: `Distance`,
    about: `How much groove the needle traced`,
  },
  trace: { name: `Trace`, about: `The level of each track of a record` },
  clock: { name: `Clock`, about: `The hours listened in` },
  decades: { name: `Decades`, about: `When the music came out` },
  connections: { name: `Connections`, about: `The names records share` },
  collection: {
    name: `Collection`,
    about: `How much of the collection is played`,
  },
  genres: { name: `Genres`, about: `What was listened to week by week` },
  'most-played': { name: `Most played`, about: `The records played most` },
  origins: { name: `Origins`, about: `Where records were made` },
}

export const SLOTS = Object.keys(SCREENS) as IdleSlot[]

const isSlot = (screen: string): screen is IdleSlot =>
  Object.hasOwn(SCREENS, screen)

/** A screen as the live state names it */
export const screenName = (screen: string): string => {
  switch (screen) {
    case `card`:
      return `The record playing`
    case `blank`:
      return `Blank`
    case `status:needle_down`:
      return `Needle down`
    case `status:end_of_side`:
      return `End of side`
    case `status:end_of_record`:
      return `End of record`
    case `status:unidentified`:
      return `Not identified`
    default:
      return isSlot(screen) ? SCREENS[screen].name : screen
  }
}
