import { isoDay } from './format.ts'

/** A month as 2026-11 */
export type Month = string

export const monthOf = (day: string): Month => day.slice(0, 7)

export const monthAfter = (month: Month, count: number): Month => {
  const [year = 0, number = 1] = month.split(`-`).map(Number)
  return monthOf(isoDay(new Date(year, number - 1 + count, 1)))
}

/** The month's days in weeks from Monday, null outside it */
export const weeksOf = (month: Month): (string | null)[] => {
  const [year = 0, number = 1] = month.split(`-`).map(Number)
  const before = (new Date(year, number - 1, 1).getDay() + 6) % 7
  const length = new Date(year, number, 0).getDate()
  return [
    ...Array.from({ length: before }, () => null),
    ...Array.from({ length }, (_, at) =>
      isoDay(new Date(year, number - 1, at + 1)),
    ),
  ]
}

export const monthText = (month: Month): string =>
  new Intl.DateTimeFormat(undefined, { month: `long`, year: `numeric` }).format(
    new Date(`${month}-01T00:00`),
  )
