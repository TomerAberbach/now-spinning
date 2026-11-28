import { expect, test } from 'vitest'
import type { ReleaseSummary } from '../api/answers.ts'
import { facetCounts, filtered, searched, sorted } from './filters.ts'
import type { Filters, Sort } from './filters.ts'

const release = (fields: Partial<ReleaseSummary>): ReleaseSummary => ({
  discogs_id: 1,
  title: `Kind of Blue`,
  artist: `Miles Davis`,
  cover_image: null,
  original_year: 1959,
  genres: [`Jazz`],
  styles: [`Modal`],
  people: [`Bill Evans`],
  studios: [`30th Street`],
  added_at: `2024-01-01T00:00:00Z`,
  plays: 3,
  last_played_at: `2026-01-01T00:00:00Z`,
  ...fields,
})
const BLUE = release({})
const HOMOGENIC = release({
  discogs_id: 2,
  title: `Homogenic`,
  artist: `Björk`,
  original_year: 1997,
  genres: [`Electronic`],
  styles: [],
  people: [],
  studios: [],
  added_at: `2025-01-01T00:00:00Z`,
  plays: 0,
  last_played_at: null,
})
const RELEASES = [BLUE, HOMOGENIC]

test.each<[Filters, ReleaseSummary[]]>([
  [{}, RELEASES],
  [{ decade: `1950s` }, [BLUE]],
  [{ tag: `Modal`, person: `Bill Evans` }, [BLUE]],
  [{ tag: `Modal`, decade: `1990s` }, []],
])(`the records filtered by %o match every filter`, (filters, expected) => {
  expect(filtered(RELEASES, filters)).toStrictEqual(expected)
})

test.each<[Sort, ReleaseSummary[]]>([
  [`title`, [HOMOGENIC, BLUE]],
  [`last`, [HOMOGENIC, BLUE]],
  [`plays`, [BLUE, HOMOGENIC]],
  [`added`, [HOMOGENIC, BLUE]],
])(`the records sort by %s`, (sort, expected) => {
  expect(sorted(RELEASES, sort)).toStrictEqual(expected)
})

test.each([
  [`bjork`, [HOMOGENIC]],
  [`blue miles`, [BLUE]],
  [`zappa`, []],
])(`a search for %s finds its records`, (query, expected) => {
  expect(searched(RELEASES, query).releases).toStrictEqual(expected)
})

test(`a search finds people with how many records they are on`, () => {
  expect(searched(RELEASES, `evans`).people).toStrictEqual([[`Bill Evans`, 1]])
})

test(`a facet's values are counted, the most first`, () => {
  const releases = [
    ...RELEASES,
    release({ discogs_id: 3, genres: [`Electronic`], styles: [] }),
  ]

  expect(facetCounts(releases, `tag`)).toStrictEqual([
    [`Electronic`, 2],
    [`Jazz`, 1],
    [`Modal`, 1],
  ])
})
