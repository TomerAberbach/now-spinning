import { useState } from 'react'
import { Button, Disclosure, DisclosurePanel } from 'react-aria-components'
import { Link } from 'react-router'
import type { DayAnswer, HistoryAnswer, SideAnswer } from '../api/answers.ts'
import { fetchAnswer } from '../api/fetch-answer.ts'
import { QUIET_BUTTON, ROW } from '../components/classes.ts'
import { Cover } from '../components/cover.tsx'
import { HistoryTabs } from '../components/history-tabs.tsx'
import { Empty } from '../components/notices.tsx'
import { Page } from '../components/page.tsx'
import { counted, longDay, timeOfDay } from '../format/format.ts'
import { isPlaying, lastHeard } from '../live/connection.ts'
import { useConnection } from '../live/live-provider.tsx'
import type { Route } from './+types/history.ts'

const historyBefore = (before: string | null) =>
  fetchAnswer<HistoryAnswer>(
    `/api/history${before === null ? `` : `?before=${before}`}`,
  )

export const clientLoader = () => historyBefore(null)

const History = ({ loaderData: newest }: Route.ComponentProps) => {
  const [older, setOlder] = useState<HistoryAnswer[]>([])
  const [isLoading, setIsLoading] = useState(false)
  const [hasFailed, setHasFailed] = useState(false)
  const pages = [newest, ...older]
  const before = pages.at(-1)?.before ?? null
  const { connection } = useConnection()
  // A side cut off by a stop has no end either
  const newestSide = newest.days[0]?.sides[0]
  const playingSince =
    isPlaying(lastHeard(connection)?.live) && newestSide?.ended_at === null
      ? newestSide.started_at
      : null
  const loadOlder = async () => {
    setIsLoading(true)
    try {
      const page = await historyBefore(before)
      setOlder(previous => [...previous, page])
      setHasFailed(false)
    } catch {
      setHasFailed(true)
    }
    setIsLoading(false)
  }
  if (!newest.history) {
    return (
      <Page title='History'>
        <HistoryTabs />
        <Empty title='The history is off'>
          <p className='text-muted'>Turn on [history] in config.toml.</p>
        </Empty>
      </Page>
    )
  }
  if (newest.days.length === 0) {
    return (
      <Page title='History'>
        <HistoryTabs />
        <Empty title='Nothing played yet'>
          <p className='text-muted'>Put a record on.</p>
        </Empty>
      </Page>
    )
  }
  return (
    <Page title='History'>
      <HistoryTabs />
      {pages
        .flatMap(({ days }) => days)
        .map(day => (
          <Day key={day.day} day={day} playingSince={playingSince} />
        ))}
      {hasFailed ? (
        <p role='alert'>The older days couldn’t be loaded.</p>
      ) : null}
      {before === null ? (
        <p className='py-6 text-center text-muted'>
          The history begins here. Earlier plays are unknown.
        </p>
      ) : (
        <Button
          className={QUIET_BUTTON}
          isDisabled={isLoading}
          onPress={() => void loadOlder()}
        >
          {isLoading ? `Loading` : `Older days`}
        </Button>
      )}
    </Page>
  )
}
export default History

const Day = ({
  day: { day, sides },
  playingSince,
}: {
  day: DayAnswer
  /** When the side playing now went on */
  playingSince: string | null
}) => (
  <section>
    <div className='flex items-baseline justify-between gap-3 pt-2'>
      <h2 className='font-display text-2xl'>{longDay(day)}</h2>
      <p className='font-mono text-sm whitespace-nowrap text-muted'>
        {counted(sides.length, `side`)}
      </p>
    </div>
    {sides.map(side => (
      <Side
        key={side.started_at}
        side={side}
        isPlaying={side.started_at === playingSince}
      />
    ))}
  </section>
)

const Side = ({
  side,
  isPlaying,
}: {
  side: SideAnswer
  isPlaying: boolean
}) => {
  const title = side.title ?? `Not identified`
  return (
    <Disclosure>
      <Button slot='trigger' className={`${ROW} w-full text-left focus-ring`}>
        <Cover src={side.cover_image} title={title} className='size-13' />
        <span className='flex min-w-0 flex-1 flex-col'>
          <span className='font-semibold'>{title}</span>
          <span className='text-muted'>
            {[
              side.side === null ? null : `Side ${side.side}`,
              counted(side.listens.length, `track`),
            ]
              .filter(Boolean)
              .join(` · `)}
          </span>
        </span>
        <span className='font-mono text-sm text-muted'>
          {isPlaying ? `Playing` : timeOfDay(side.started_at)}
        </span>
      </Button>
      <DisclosurePanel className='pl-4'>
        <ol>
          {side.listens.map(listen => (
            <li key={listen.started_at} className={ROW}>
              <span className='w-8 font-mono text-sm text-muted'>
                {listen.position}
              </span>
              <span className='flex-1'>{listen.title ?? `Not identified`}</span>
              <span className='font-mono text-sm text-muted'>
                {timeOfDay(listen.started_at)}
              </span>
            </li>
          ))}
        </ol>
        {side.in_collection ? (
          <Link
            to={`/collection/${side.discogs_id}`}
            className='flex min-h-11 items-center font-semibold text-ink'
          >
            Open the record
          </Link>
        ) : null}
      </DisclosurePanel>
    </Disclosure>
  )
}
