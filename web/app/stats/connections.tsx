import { useState } from 'react'
import { Button, Input, SearchField } from 'react-aria-components'
import { Link } from 'react-router'
import type { ConnectionsAnswer } from '../api/answers.ts'
import { folded } from '../collection/filters.ts'
import { INPUT, ROW } from '../components/classes.ts'
import { Empty, Note } from '../components/notices.tsx'
import { counted } from '../format/format.ts'
import { arcPath, arcsOf } from './geometry.ts'
import { Headline } from './parts.tsx'

const WIDTH = 350
const BASELINE = 180

export const Connections = ({
  answer: { releases, credits },
}: {
  answer: ConnectionsAnswer
}) => {
  const [name, setName] = useState<string | null>(null)
  const [query, setQuery] = useState(``)
  if (credits.length === 0) {
    return <Empty title='No two records share a credit' />
  }
  const followed = credits.find(credit => credit.name === name) ?? credits[0]
  const step = WIDTH / releases.length
  const found = credits.filter(credit =>
    folded(credit.name).includes(folded(query.trim())),
  )
  return (
    <>
      <Headline>
        {counted(credits.length, `name`)} on more than one record
      </Headline>
      <svg viewBox={`0 0 ${WIDTH} 190`} className='w-full fill-none'>
        <title>
          The records by year, joined where one name is credited on both
        </title>
        {credits.map(credit =>
          arcsOf(credit.indexes).map(arc => (
            <path
              key={`${credit.name} ${arc.join(`-`)}`}
              d={arcPath(arc, step, BASELINE)}
              className={
                credit === followed
                  ? `stroke-accent [stroke-width:3]`
                  : `stroke-line`
              }
            />
          )),
        )}
        <path d={`M0 ${BASELINE}H${WIDTH}`} className='stroke-ink' />
      </svg>
      {followed === undefined ? null : (
        <Note title={followed.name}>
          <ul>
            {followed.indexes.map(index => {
              const release = releases[index]
              return release === undefined ? null : (
                <li key={release.discogs_id}>
                  <Link
                    to={`/collection/${release.discogs_id}`}
                    className={ROW}
                  >
                    <span className='min-w-0 flex-1'>{release.title}</span>
                    <span className='font-mono text-sm text-muted'>
                      {release.original_year}
                    </span>
                  </Link>
                </li>
              )
            })}
          </ul>
        </Note>
      )}
      <SearchField aria-label='Find a name' value={query} onChange={setQuery}>
        <Input placeholder='Find a name' className={INPUT} />
      </SearchField>
      <ul>
        {found.slice(0, 40).map(credit => (
          <li key={credit.name}>
            <Button
              className={`${ROW} w-full text-left focus-ring`}
              onPress={() => {
                setName(credit.name)
                scrollTo({ top: 0 })
              }}
            >
              <span className='flex-1'>{credit.name}</span>
              <span className='text-muted'>
                {counted(credit.indexes.length, `record`)}
              </span>
            </Button>
          </li>
        ))}
      </ul>
      <p className='text-muted'>
        Discogs gives people no ID, so two people of one name count as one.
      </p>
    </>
  )
}
