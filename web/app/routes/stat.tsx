import { Link, useSearchParams } from 'react-router'
import type { IdleSlot, RangeAnswer, RangeStatsAnswer } from '../api/answers.ts'
import { fetchAnswer, hasStatus } from '../api/fetch-answer.ts'
import { QUIET_BUTTON } from '../components/classes.ts'
import { Empty } from '../components/notices.tsx'
import { dayFrom, dayOf } from '../format/format.ts'
import { RangePicker } from '../stats/range-picker.tsx'
import {
  Clock,
  CollectionGrid,
  Decades,
  Distance,
  Genres,
  Listening,
  MostPlayed,
} from '../stats/ranged-charts.tsx'
import { StatPage } from '../stats/stat-page.tsx'
import type { Route } from './+types/stat.ts'
import NotFound from './not-found.tsx'

export const clientLoader = ({ request }: Route.ClientLoaderArgs) =>
  fetchAnswer<RangeAnswer>(`/api/stats${new URL(request.url).search}`)

const Stat = ({
  loaderData: { stats },
  params: { slot },
}: Route.ComponentProps) =>
  isRanged(slot) ? (
    <StatPage slot={slot}>
      {stats === null ? (
        <Empty title='Nothing played yet'>
          <p className='text-muted'>
            Put a record on, or turn on [history] in config.toml.
          </p>
        </Empty>
      ) : (
        <Ranged slot={slot} stats={stats} />
      )}
    </StatPage>
  ) : (
    <NotFound />
  )
export default Stat

export const ErrorBoundary = ({ error, params }: Route.ErrorBoundaryProps) => {
  if (!hasStatus(error, 400) || !isRanged(params.slot)) {
    throw error
  }
  return (
    <StatPage slot={params.slot}>
      <Empty title='Those aren’t days to count over'>
        <Link to={`/history/stats/${params.slot}`} className={QUIET_BUTTON}>
          Show the last year
        </Link>
      </Empty>
    </StatPage>
  )
}

type RangedSlot = Exclude<IdleSlot, `connections` | `trace` | `origins`>

const isRanged = (slot: string): slot is RangedSlot =>
  Object.hasOwn(CHARTS, slot)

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
  'most-played': MostPlayed,
}
