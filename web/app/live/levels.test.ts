import { expect, test } from 'vitest'
import { levelHeight, levelsAfter, levelsPath, NO_LEVELS } from './levels.ts'

const batch = (number: number, ...dbfs: number[]) => ({
  number,
  period_ms: 1000,
  dbfs,
})

test(`a batch's levels are placed back from when it was heard`, () => {
  const { levels } = levelsAfter(NO_LEVELS, {
    batch: batch(1, -30, -20),
    at: 5000,
  })

  expect(levels).toStrictEqual([
    { at: 4000, dbfs: -30 },
    { at: 5000, dbfs: -20 },
  ])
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
    [
      { at: 57_000, dbfs: -110 },
      { at: 60_000, dbfs: 0 },
    ],
    60_000,
    100,
    50,
  )

  expect(path).toBe(`M95.0 50.0L100.0 0.0`)
})

test(`the line is broken where nothing was heard`, () => {
  const path = levelsPath(
    [
      { at: 0, dbfs: 0 },
      { at: 60_000, dbfs: 0 },
    ],
    60_000,
    100,
    50,
  )

  expect(path).toBe(`M0.0 0.0M100.0 0.0`)
})

test(`a level below the range is drawn at its bottom`, () => {
  expect(levelHeight(-200, 50)).toBe(50)
})
