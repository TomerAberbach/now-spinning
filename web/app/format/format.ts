/** As a sleeve prints it: 4:12, or 1:02:30 past an hour */
export const clock = (ms: number): string => {
  const seconds = Math.max(0, Math.round(ms / 1000))
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  const rest = String(seconds % 60).padStart(2, `0`)
  return hours > 0
    ? `${hours}:${String(minutes).padStart(2, `0`)}:${rest}`
    : `${minutes}:${rest}`
}

export const minutesText = (minutes: number): string => {
  const rounded = Math.round(minutes)
  if (rounded < 60) {
    return `${rounded} min`
  }
  const rest = rounded % 60
  return rest === 0
    ? `${Math.floor(rounded / 60)} h`
    : `${Math.floor(rounded / 60)} h ${rest} min`
}

export const timeOfDay = (at: string | number): string =>
  new Intl.DateTimeFormat(undefined, {
    hour: `numeric`,
    minute: `2-digit`,
  }).format(new Date(at))

/** A moment's day, with its year where that isn't this one */
export const dayOf = (at: string | Date, now = new Date()): string => {
  const date = new Date(at)
  return new Intl.DateTimeFormat(undefined, {
    month: `short`,
    day: `numeric`,
    year: date.getFullYear() === now.getFullYear() ? undefined : `numeric`,
  }).format(date)
}

/** A calendar day, with its year where that isn't this one. A bare date would
 * be read as UTC's */
export const longDay = (day: string, now = new Date()): string => {
  const date = dayFrom(day)
  return new Intl.DateTimeFormat(undefined, {
    weekday: `long`,
    month: `long`,
    day: `numeric`,
    year: date.getFullYear() === now.getFullYear() ? undefined : `numeric`,
  }).format(date)
}

export const waitText = (ms: number): string => {
  const minutes = Math.max(1, Math.ceil(ms / 60_000))
  return minutes < 90 ? `${minutes} min` : `${Math.round(minutes / 60)} h`
}

export const counted = (count: number, noun: string): string =>
  `${count} ${noun}${count === 1 ? `` : `s`}`

export const capitalized = (text: string): string =>
  text.charAt(0).toUpperCase() + text.slice(1)

export const addDays = (date: Date, days: number): Date => {
  const moved = new Date(date)
  moved.setDate(moved.getDate() + days)
  return moved
}

/** A calendar day in the browser's zone */
export const isoDay = (date: Date): string =>
  [
    date.getFullYear(),
    String(date.getMonth() + 1).padStart(2, `0`),
    String(date.getDate()).padStart(2, `0`),
  ].join(`-`)

/** A calendar day from its ISO form, at the browser's midnight */
export const dayFrom = (iso: string): Date => new Date(`${iso}T00:00`)

/** The longest time between two moments next to each other, oldest first */
export const longestWait = (moments: readonly string[]): number =>
  Math.max(
    ...moments
      .slice(1)
      .map((at, index) => Date.parse(at) - Date.parse(moments[index] ?? at)),
  )

const DAY_MS = 86_400_000

/** A wait in days, or in hours below two */
export const longWaitText = (ms: number): string =>
  ms < 2 * DAY_MS
    ? counted(Math.max(1, Math.round(ms / 3_600_000)), `hour`)
    : counted(Math.round(ms / DAY_MS), `day`)
