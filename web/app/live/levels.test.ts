import { expect, test } from 'vitest'
import { levelHeight, levelsAfter, levelsPath, NO_LEVELS } from './levels.ts'

const batch = (number: number, ...dbfs: number[]) => ({
  number,
  period_ms: 1000,
  dbfs,
})
const level = (at: number, dbfs: number, periodMs = 1000) => ({
  at,
  dbfs,
  periodMs,
})

test(`a batch's levels are placed back from when it was heard`, () => {
  const { levels } = levelsAfter(NO_LEVELS, {
    batch: batch(1, -30, -20),
    at: 5000,
  })

  expect(levels).toStrictEqual([level(4000, -30), level(5000, -20)])
})

test(`a batch repeated adds nothing`, () => {
  const once = levelsAfter(NO_LEVELS, { batch: batch(1, -20), at: 1000 })

  const twice = levelsAfter(once, { batch: batch(1, -20), at: 16_000 })

  expect(twice.levels).toStrictEqual(once.levels)
})

test(`levels older than a minute are dropped`, () => {
  const before = levelsAfter(NO_LEVELS, { batch: batch(1, -20), at: 0 })

  const { levels } = levelsAfter(before, { batch: batch(2, -40), at: 61_000 })

  expect(levels.map(({ dbfs }) => dbfs)).toStrictEqual([-40])
})

test(`the newest level is drawn at the right, louder higher`, () => {
  const path = levelsPath(
    [level(57_000, -110), level(60_000, 0)],
    60_000,
    100,
    50,
  )

  expect(path).toBe(`M95.0 50.0L100.0 0.0`)
})

test(`the line is broken where nothing was heard`, () => {
  const path = levelsPath([level(0, 0), level(60_000, 0)], 60_000, 100, 50)

  expect(path).toBe(`M0.0 0.0M100.0 0.0`)
})

test(`levels measured further apart are joined`, () => {
  const path = levelsPath(
    [level(50_000, 0, 10_000), level(60_000, 0, 10_000)],
    60_000,
    60,
    50,
  )

  expect(path).toBe(`M50.0 0.0L60.0 0.0`)
})

test(`a level below the range is drawn at its bottom`, () => {
  expect(levelHeight(-200, 50)).toBe(50)
})
