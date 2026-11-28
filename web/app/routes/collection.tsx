import { useState } from 'react'
import {
  Button,
  Input,
  SearchField,
  ToggleButton,
  ToggleButtonGroup,
} from 'react-aria-components'
import { Link, useSearchParams } from 'react-router'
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
import { Empty, Note } from '../components/notices.tsx'
import { Page } from '../components/page.tsx'
import { ReleaseRow } from '../components/release-row.tsx'
import { Sheet } from '../components/sheet.tsx'
import { counted, dayOf } from '../format/format.ts'
import { useSetParam } from '../routing.ts'
import type { Route } from './+types/collection.ts'

export const clientLoader = () =>
  fetchAnswer<CollectionAnswer>(`/api/collection`)

export { shouldRevalidate } from '../routing.ts'

const Collection = ({ loaderData: { releases } }: Route.ComponentProps) => {
  const [params] = useSearchParams()
  const set = useSetParam()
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
            {FACETS.map(facet =>
              filters[facet] === undefined ? (
                <Button
                  key={facet}
                  className={CHIP}
                  onPress={() => setOpenFacet(facet)}
                >
                  {FACET_NAMES[facet]}
                </Button>
              ) : (
                <Button
                  key={facet}
                  aria-label={`Remove the filter ${filters[facet]}`}
                  className={`${CHIP} bg-ink text-white`}
                  onPress={() => set(facet, null)}
                >
                  {filters[facet]} ×
                </Button>
              ),
            )}
          </div>
          <ToggleButtonGroup
            aria-label='Sort by'
            selectionMode='single'
            disallowEmptySelection
            selectedKeys={[sort]}
            onSelectionChange={keys => set(`sort`, String([...keys][0]))}
            className='flex flex-wrap gap-2'
          >
            {SORTS.map(one => (
              <ToggleButton key={one} id={one} className={CHIP}>
                {SORT_NAMES[one]}
              </ToggleButton>
            ))}
          </ToggleButtonGroup>
          <Releases releases={sorted(filtered(releases, filters), sort)} />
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
            set(openFacet, value)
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

const Releases = ({ releases }: { releases: readonly ReleaseSummary[] }) => (
  <>
    <p className='font-mono text-sm text-muted'>
      {counted(releases.length, `record`)}
    </p>
    <ul className='lg:grid lg:grid-cols-2 lg:gap-x-10'>
      {releases.map(release => (
        <ReleaseRow key={release.discogs_id} release={release}>
          {release.last_played_at === null
            ? `No play`
            : dayOf(release.last_played_at)}
        </ReleaseRow>
      ))}
    </ul>
  </>
)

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
          <Releases releases={found.releases} />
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
    <Sheet title={FACET_NAMES[facet]} isOpen onOpenChange={onClose}>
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
