import { expect, test } from 'vitest'
import { monthAfter, weeksOf } from './month.ts'

test.each([
  [`2026-11`, 1, `2026-12`],
  [`2026-12`, 1, `2027-01`],
  [`2026-01`, -1, `2025-12`],
])(`the month %s moved by %d is %s`, (month, count, moved) => {
  expect(monthAfter(month, count)).toBe(moved)
})

test(`a month starts under its first weekday and holds all its days`, () => {
  const days = weeksOf(`2026-11`)

  // November 1, 2026 is a Sunday
  expect(days.indexOf(`2026-11-01`)).toBe(6)
  expect(days.at(-1)).toBe(`2026-11-30`)
})
