import { Link, useNavigation, useSearchParams } from 'react-router'
import type {
  ConnectionsAnswer,
  IdleSlot,
  OriginsAnswer,
  RangeAnswer,
  RangeStatsAnswer,
  TracesAnswer,
} from '../api/answers.ts'
import { fetchAnswer } from '../api/fetch-answer.ts'
import { QUIET_BUTTON } from '../components/classes.ts'
import { Empty } from '../components/notices.tsx'
import { Page } from '../components/page.tsx'
import { dayOf } from '../format/format.ts'
import { screenName, SLOTS } from '../panel/slots.ts'
import { Connections } from '../stats/connections.tsx'
import type { Land } from '../stats/map.ts'
import { Origins } from '../stats/origins.tsx'
import { RangePicker } from '../stats/range-picker.tsx'
import { dayFrom, rangeQuery } from '../stats/range.ts'
import {
  Clock,
  CollectionGrid,
  Decades,
  Distance,
  Genres,
  Listening,
  MostPlayed,
} from '../stats/ranged-charts.tsx'
import { Traces } from '../stats/traces.tsx'
import type { Route } from './+types/stat.ts'

export const clientLoader = async ({
  params,
  request,
}: Route.ClientLoaderArgs) => {
  const slot = SLOTS.find(one => one.slot === params.slot)?.slot
  switch (slot) {
    case undefined:
      // React Router hands a thrown response to the error boundary

      throw new Response(null, { status: 404 })
    case `connections`:
      return {
        slot,
        answer: await fetchAnswer<ConnectionsAnswer>(`/api/stats/connections`),
      } as const
    case `trace`:
      return {
        slot,
        answer: await fetchAnswer<TracesAnswer>(`/api/stats/traces`),
      } as const
    case `origins`: {
      const [answer, land] = await Promise.all([
        fetchAnswer<OriginsAnswer>(`/api/stats/origins`),
        fetchAnswer<Land>(`/api/stats/land`),
      ])
      return { slot, answer, land } as const
    }
    case `listening`:
    case `distance`:
    case `clock`:
    case `decades`:
    case `collection`:
    case `genres`:
    case `most_played`:
      return {
        slot,
        answer: await fetchAnswer<RangeAnswer>(
          `/api/stats?${rangeQuery(new URL(request.url).searchParams, new Date())}`,
        ),
      } as const
  }
}

const Stat = ({ loaderData }: Route.ComponentProps) => {
  const isLoading = useNavigation().state === `loading`
  return (
    <Page title={screenName(loaderData.slot)}>
      <Link
        to='/history/stats'
        className='flex min-h-11 items-center self-start text-ink'
      >
        All stats
      </Link>
      <div
        className={`flex flex-col gap-3.5 ${isLoading ? `opacity-50` : ``}`}
        aria-busy={isLoading}
      >
        <Chart data={loaderData} />
      </div>
    </Page>
  )
}
export default Stat

const Chart = ({ data }: { data: Route.ComponentProps[`loaderData`] }) => {
  switch (data.slot) {
    case `connections`:
      return <Connections answer={data.answer} />
    case `trace`:
      return <Traces answer={data.answer} />
    case `origins`:
      return <Origins answer={data.answer} land={data.land} />
    case `listening`:
    case `distance`:
    case `clock`:
    case `decades`:
    case `collection`:
    case `genres`:
    case `most_played`:
      return data.answer.stats === null ? (
        <Empty title='Nothing played yet'>
          <p className='text-muted'>
            Put a record on, or turn on [history] in config.toml.
          </p>
        </Empty>
      ) : (
        <Ranged slot={data.slot} stats={data.answer.stats} />
      )
  }
}

type RangedSlot = Exclude<IdleSlot, `connections` | `trace` | `origins`>

const Ranged = ({
  slot,
  stats,
}: {
  slot: RangedSlot
  stats: RangeStatsAnswer
}) => {
  const [, setParams] = useSearchParams()
  const RangedChart = CHARTS[slot]
  const isEmpty = !stats.day_seconds.some(Boolean)
  return (
    <>
      <RangePicker first={stats.first} last={stats.last} />
      <p className='font-mono text-sm text-muted'>
        {dayOf(dayFrom(stats.first))} to {dayOf(dayFrom(stats.last))}
      </p>
      {isEmpty ? (
        <Empty title='Nothing played in these days'>
          <button
            type='button'
            className={QUIET_BUTTON}
            onClick={() => setParams({ days: `all` })}
          >
            Show everything
          </button>
        </Empty>
      ) : (
        <RangedChart key={`${stats.first} ${stats.last}`} stats={stats} />
      )}
    </>
  )
}

const CHARTS: Record<
  RangedSlot,
  (props: { stats: RangeStatsAnswer }) => React.ReactNode
> = {
  listening: Listening,
  distance: Distance,
  clock: Clock,
  decades: Decades,
  collection: CollectionGrid,
  genres: Genres,
  most_played: MostPlayed,
}
