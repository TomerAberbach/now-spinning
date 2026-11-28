import type { ReleaseSummary } from '../api/answers.ts'

export const FACETS = [`artist`, `tag`, `decade`, `person`, `studio`] as const
export type Facet = (typeof FACETS)[number]
export type Filters = Partial<Record<Facet, string>>

export const SORTS = [`title`, `last`, `plays`, `added`] as const
export type Sort = (typeof SORTS)[number]

const valuesOf = (release: ReleaseSummary, facet: Facet): readonly string[] => {
  switch (facet) {
    case `artist`:
      return release.artist === null ? [] : [release.artist]
    case `tag`:
      return [...new Set([...release.genres, ...release.styles])]
    case `decade`:
      return release.original_year === null
        ? []
        : [`${Math.floor(release.original_year / 10) * 10}s`]
    case `person`:
      return release.people
    case `studio`:
      return release.studios
  }
}

/** Each value of a facet with how many records have it, the most first */
export const facetCounts = (
  releases: readonly ReleaseSummary[],
  facet: Facet,
): [value: string, count: number][] => {
  const counts = new Map<string, number>()
  for (const release of releases) {
    for (const value of valuesOf(release, facet)) {
      counts.set(value, (counts.get(value) ?? 0) + 1)
    }
  }
  const entries = [...counts]
  return facet === `decade`
    ? entries.toSorted(([left], [right]) => left.localeCompare(right))
    : entries.toSorted(
        ([left, leftCount], [right, rightCount]) =>
          rightCount - leftCount || left.localeCompare(right),
      )
}

export const tagCounts = (
  releases: readonly ReleaseSummary[],
): [tag: string, count: number][] => facetCounts(releases, `tag`)

export const filtered = (
  releases: readonly ReleaseSummary[],
  filters: Filters,
): ReleaseSummary[] =>
  releases.filter(release =>
    FACETS.every(facet => {
      const value = filters[facet]
      return value === undefined || valuesOf(release, facet).includes(value)
    }),
  )

export const sorted = (
  releases: readonly ReleaseSummary[],
  sort: Sort,
): ReleaseSummary[] => releases.toSorted(COMPARE[sort])

const COMPARE: Record<
  Sort,
  (left: ReleaseSummary, right: ReleaseSummary) => number
> = {
  title: (left, right) => left.title.localeCompare(right.title),
  // Unplayed first, then the longest since a play
  last: (left, right) =>
    (left.last_played_at ?? ``).localeCompare(right.last_played_at ?? ``),
  plays: (left, right) => right.plays - left.plays,
  added: (left, right) =>
    (right.added_at ?? ``).localeCompare(left.added_at ?? ``),
}

/** The records whose title or artist match every word, and the people and
 * studios that do */
export const searched = (
  releases: readonly ReleaseSummary[],
  query: string,
): {
  releases: ReleaseSummary[]
  people: [name: string, count: number][]
  studios: [name: string, count: number][]
} => {
  const words = folded(query).split(/\s+/u).filter(Boolean)
  const matches = (text: string) => {
    const foldedText = folded(text)
    return words.every(word => foldedText.includes(word))
  }
  return {
    releases: releases.filter(({ title, artist }) =>
      matches(`${title} ${artist ?? ``}`),
    ),
    people: facetCounts(releases, `person`).filter(([name]) => matches(name)),
    studios: facetCounts(releases, `studio`).filter(([name]) => matches(name)),
  }
}

/** Without case or accents, so "bjork" finds Björk */
export const folded = (text: string): string =>
  text
    .normalize(`NFD`)
    .replaceAll(/\p{Diacritic}/gu, ``)
    .toLowerCase()
