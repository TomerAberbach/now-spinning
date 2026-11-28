import { expect, test } from 'vitest'
import {
  clock,
  counted,
  longestWait,
  longWaitText,
  minutesText,
  waitText,
} from './format.ts'

test.each([
  [0, `0:00`],
  [90_400, `1:30`],
  [3_750_000, `1:02:30`],
  [-5, `0:00`],
])(`%d ms is written as %s`, (ms, text) => {
  expect(clock(ms)).toBe(text)
})

test.each([
  [12, `12 min`],
  [60, `1 h`],
  [75.4, `1 h 15 min`],
])(`%d minutes are written as %s`, (minutes, text) => {
  expect(minutesText(minutes)).toBe(text)
})

test.each([
  [1000, `1 min`],
  [12 * 60_000, `12 min`],
  [20 * 3_600_000, `20 h`],
])(`a wait of %d ms is written as %s`, (ms, text) => {
  expect(waitText(ms)).toBe(text)
})

test.each([
  [1, `1 record`],
  [0, `0 records`],
])(`%d is counted as %s`, (count, text) => {
  expect(counted(count, `record`)).toBe(text)
})

test(`the longest wait is between plays next to each other`, () => {
  expect(
    longWaitText(
      longestWait([
        `2026-01-01T00:00:00Z`,
        `2026-01-03T00:00:00Z`,
        `2026-01-13T00:00:00Z`,
      ]),
    ),
  ).toBe(`10 days`)
})
