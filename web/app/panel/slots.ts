import type { IdleSlot } from '../api/answers.ts'

/** Every idle screen, in the order the panel goes through them */
export const SLOTS: readonly { slot: IdleSlot; name: string }[] = [
  { slot: `listening`, name: `Listening` },
  { slot: `distance`, name: `Distance` },
  { slot: `trace`, name: `Trace` },
  { slot: `clock`, name: `Clock` },
  { slot: `decades`, name: `Decades` },
  { slot: `connections`, name: `Connections` },
  { slot: `collection`, name: `Collection` },
  { slot: `genres`, name: `Genres` },
  { slot: `most_played`, name: `Most played` },
  { slot: `origins`, name: `Origins` },
]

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
    case `status:unidentified`:
      return `Not identified`
    default:
      return SLOTS.find(({ slot }) => slot === screen)?.name ?? screen
  }
}
