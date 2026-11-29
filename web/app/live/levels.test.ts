import { expect, test } from 'vitest'
import { levelHeight, levelsPath } from './levels.ts'

const batch = (periodMs: number, ...dbfs: number[]) => ({
  period_ms: periodMs,
  dbfs,
})

test(`the newest level is drawn at the right, louder higher`, () => {
  const path = levelsPath([batch(3000, -110, 0)], 100, 50)

  expect(path).toBe(`M100.0 0.0L95.0 50.0`)
})

test(`a batch is drawn before the one after it, by that one's period`, () => {
  const path = levelsPath([batch(6000, -110), batch(3000, 0, 0)], 100, 50)

  expect(path).toBe(`M100.0 0.0L95.0 0.0L90.0 50.0`)
})

test(`levels older than a minute are left out`, () => {
  const path = levelsPath([batch(30_000, 0, 0, 0, 0)], 100, 50)

  expect(path).toBe(`M100.0 0.0L50.0 0.0L0.0 0.0`)
})

test(`a level below the range is drawn at its bottom`, () => {
  expect(levelHeight(-200, 50)).toBe(50)
})
