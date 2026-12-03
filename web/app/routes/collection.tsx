import { useState } from 'react'
import { Button, Input, SearchField } from 'react-aria-components'
import { Link } from 'react-router'
import type { CollectionAnswer, ReleaseSummary } from '../api/answers.ts'
import { fetchAnswer } from '../api/fetch-answer.ts'
import {
  facetCounts,
  FACETS,
  filtered,
  searched,
  sorted,
  SORTS,
} from '../collection/filters.ts'
import type { Facet, Filters, Sort } from '../collection/filters.ts'
import { CHIP, INPUT, QUIET_BUTTON, ROW } from '../components/classes.ts'
import { Chevron, Icon, RECORD } from '../components/icons.tsx'
import { Empty, Note } from '../components/notices.tsx'
import { Page } from '../components/page.tsx'
import { ReleaseRow } from '../components/release-row.tsx'
import { Select } from '../components/select.tsx'
import { Sheet } from '../components/sheet.tsx'
import { counted, dayOf } from '../format/format.ts'
import { useChosenParams } from '../routing.ts'
import type { Route } from './+types/collection.ts'

export const clientLoader = () =>
  fetchAnswer<CollectionAnswer>(`/api/collection`)

export { shouldRevalidate } from '../routing.ts'

const Collection = ({ loaderData: { releases } }: Route.ComponentProps) => {
  const [params, changeParams] = useChosenParams()
  const [query, setQuery] = useState(``)
  const [openFacet, setOpenFacet] = useState<Facet | null>(null)
  const filters = filtersIn(params)
  const sort = sortIn(params)
  if (releases.length === 0) {
    return (
      <Page title='Collection'>
        <Empty title='No vinyl in your Discogs collection'>
          <p className='text-muted'>Only vinyl is fetched.</p>
          <Link to='/data' className={QUIET_BUTTON}>
            Fetch the collection
          </Link>
        </Empty>
      </Page>
    )
  }
  const shown = sorted(filtered(releases, filters), sort)
  return (
    <Page title='Collection' isWide>
      <SearchField
        aria-label='Search records, people and studios'
        value={query}
        onChange={setQuery}
      >
        <Input
          placeholder='Search records, people, studios'
          className={INPUT}
        />
      </SearchField>
      {query.trim() === `` ? (
        <>
          <div className='flex flex-wrap gap-2'>
            <Link
              to='/pick'
              className={`${CHIP} gap-1.5 border-ink font-semibold`}
            >
              <Icon path={RECORD} size={16} />
              Pick a record
            </Link>
            {FACETS.map(facet =>
              filters[facet] === undefined ? (
                <Button
                  key={facet}
                  className={`${CHIP} gap-1.5`}
                  onPress={() => setOpenFacet(facet)}
                >
                  {FACET_NAMES[facet]}
                  <Chevron direction='down' />
                </Button>
              ) : (
                <Button
                  key={facet}
                  aria-label={`Remove the filter ${filters[facet]}`}
                  data-selected
                  className={`${CHIP} max-w-full gap-2`}
                  onPress={() => changeParams({ [facet]: null })}
                >
                  <span className='truncate'>{filters[facet]}</span>
                  <Icon path='M5 5l14 14M19 5L5 19' size={14} />
                </Button>
              ),
            )}
          </div>
          <div className='flex flex-wrap items-center justify-between gap-x-4 gap-y-2'>
            <p className='text-muted'>{counted(shown.length, `record`)}</p>
            <Select
              label='Sort by'
              options={SORTS.map(one => ({ id: one, text: SORT_NAMES[one] }))}
              chosen={sort}
              onChoose={one => changeParams({ sort: one })}
            />
          </div>
          <Releases releases={shown} sort={sort} />
        </>
      ) : (
        <SearchResults releases={releases} query={query} onClear={setQuery} />
      )}
      {openFacet === null ? null : (
        <FacetSheet
          facet={openFacet}
          releases={filtered(releases, filters)}
          onClose={() => setOpenFacet(null)}
          onChoose={value => {
            changeParams({ [openFacet]: value })
            setOpenFacet(null)
          }}
        />
      )}
    </Page>
  )
}
export default Collection

const FACET_NAMES: Record<Facet, string> = {
  artist: `Artist`,
  tag: `Genre`,
  decade: `Decade`,
  person: `People`,
  studio: `Studio`,
}

const SORT_NAMES: Record<Sort, string> = {
  title: `Title`,
  last: `Longest unplayed`,
  plays: `Plays`,
  added: `Added`,
}

const filtersIn = (params: URLSearchParams): Filters =>
  Object.fromEntries(
    FACETS.flatMap(facet => {
      const value = params.get(facet)
      return value === null ? [] : [[facet, value]]
    }),
  )

const sortIn = (params: URLSearchParams): Sort =>
  SORTS.find(sort => sort === params.get(`sort`)) ?? `title`

const Releases = ({
  releases,
  sort,
}: {
  releases: readonly ReleaseSummary[]
  sort: Sort
}) => (
  <ul className='lg:grid lg:grid-cols-2 lg:gap-x-12'>
    {releases.map(release => (
      <ReleaseRow key={release.discogs_id} release={release}>
        {sortedOn(release, sort)}
      </ReleaseRow>
    ))}
  </ul>
)

/** What a sort orders a record by, and its last play where that is its title */
const sortedOn = (release: ReleaseSummary, sort: Sort): string => {
  switch (sort) {
    case `title`:
    case `last`:
      return release.last_played_at === null
        ? `Not played`
        : dayOf(release.last_played_at)
    case `plays`:
      return counted(release.plays, `play`)
    case `added`:
      return release.added_at === null ? `` : dayOf(release.added_at)
  }
}

const SearchResults = ({
  releases,
  query,
  onClear,
}: {
  releases: readonly ReleaseSummary[]
  query: string
  onClear: (query: string) => void
}) => {
  const found = searched(releases, query)
  if (
    found.releases.length + found.people.length + found.studios.length ===
    0
  ) {
    return (
      <Empty title={`Nothing matches “${query.trim()}”`}>
        <p className='text-muted'>
          If you added the record lately, fetch the collection.
        </p>
        <Link to='/data' className={QUIET_BUTTON}>
          Data
        </Link>
      </Empty>
    )
  }
  return (
    <>
      {found.releases.length === 0 ? null : (
        <>
          <h2 className='font-display text-2xl'>Records</h2>
          <Releases releases={found.releases} sort='title' />
        </>
      )}
      <Found
        title='People'
        facet='person'
        values={found.people}
        onChoose={() => onClear(``)}
      />
      <Found
        title='Studios'
        facet='studio'
        values={found.studios}
        onChoose={() => onClear(``)}
      />
    </>
  )
}

const Found = ({
  title,
  facet,
  values,
  onChoose,
}: {
  title: string
  facet: Facet
  values: readonly [string, number][]
  onChoose: () => void
}) =>
  values.length === 0 ? null : (
    <>
      <h2 className='font-display text-2xl'>{title}</h2>
      <ul>
        {values.map(([value, count]) => (
          <li key={value}>
            <Link
              to={`/collection?${new URLSearchParams({ [facet]: value }).toString()}`}
              className={ROW}
              onClick={onChoose}
            >
              <span className='flex-1 font-semibold'>{value}</span>
              <span className='text-muted'>On {counted(count, `record`)}</span>
            </Link>
          </li>
        ))}
      </ul>
    </>
  )

const FacetSheet = ({
  facet,
  releases,
  onClose,
  onChoose,
}: {
  facet: Facet
  releases: readonly ReleaseSummary[]
  onClose: () => void
  onChoose: (value: string) => void
}) => {
  const listed = releases.filter(
    release => facet !== `person` || release.people.length > 0,
  ).length
  return (
    <Sheet title={FACET_NAMES[facet]} onClose={onClose}>
      {facet === `person` && listed < releases.length ? (
        <Note>
          <p>
            Discogs lists people for {listed} of these {releases.length}
            {` `}
            records. This filter leaves out the rest.
          </p>
        </Note>
      ) : null}
      <ul>
        {facetCounts(releases, facet).map(([value, count]) => (
          <li key={value}>
            <Button
              className={`${ROW} w-full text-left focus-ring`}
              onPress={() => onChoose(value)}
            >
              <span className='flex-1'>{value}</span>
              <span className='font-mono text-sm text-muted'>{count}</span>
            </Button>
          </li>
        ))}
      </ul>
    </Sheet>
  )
}
