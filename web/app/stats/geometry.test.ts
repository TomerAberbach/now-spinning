import { expect, test } from 'vitest'
import {
  arcPath,
  arcsOf,
  hourPath,
  shadeOf,
  streamBands,
  tracePath,
} from './geometry.ts'

test.each([
  [0, 10, 0],
  [0.1, 10, 1],
  [5, 10, 2],
  [10, 10, 4],
  [0, 0, 0],
])(`%d of at most %d is shade %d`, (value, most, shade) => {
  expect(shadeOf(value, most)).toBe(shade)
})

test(`noon is at the top of the outer ring`, () => {
  expect(hourPath(12)).toMatch(/^M0\.00 -92\.00L0\.00 -140\.00/u)
})

test(`bands stack without a gap, the fullest column filling the height`, () => {
  const bands = streamBands(
    [
      { name: `Jazz`, values: [1, 3] },
      { name: `Rock`, values: [1, 1] },
    ],
    100,
    40,
  )

  expect(bands).toStrictEqual([
    { name: `Jazz`, path: `M0.0 10.0L100.0 0.0L100.0 30.0L0.0 20.0Z` },
    { name: `Rock`, path: `M0.0 20.0L100.0 30.0L100.0 40.0L0.0 30.0Z` },
  ])
})

test(`a name's places are joined each to the next`, () => {
  expect(arcsOf([1, 4, 9])).toStrictEqual([
    [1, 4],
    [4, 9],
  ])
})

test(`an arc spans its places`, () => {
  expect(arcPath([0, 2], 10, 50)).toBe(`M5 50A10 10 0 0 1 25 50`)
})

test(`a trace is flat where its track was unheard`, () => {
  expect(tracePath({ levels: [0, 1], start: 0.5, end: 1 }, 100, 20, 10)).toBe(
    `M0 20L50.0 20L50.0 20.0L100.0 10.0L100.0 20L100 20`,
  )
})

test(`a lone column fills the width`, () => {
  const bands = streamBands([{ name: `Jazz`, values: [2] }], 100, 40)

  expect(bands).toStrictEqual([
    { name: `Jazz`, path: `M0.0 0.0L100.0 0.0L100.0 40.0L0.0 40.0Z` },
  ])
})
