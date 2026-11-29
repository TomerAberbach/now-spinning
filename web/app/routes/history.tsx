import { lazy, Suspense, useState } from 'react'
import { Button, Disclosure, DisclosurePanel } from 'react-aria-components'
import { Link, useSearchParams } from 'react-router'
import type { DayAnswer, HistoryAnswer, SideAnswer } from '../api/answers.ts'
import { fetchAnswer } from '../api/fetch-answer.ts'
import { LINK, QUIET_BUTTON, ROW } from '../components/classes.ts'
import { Cover } from '../components/cover.tsx'
import { HistoryTabs } from '../components/history-tabs.tsx'
import { Chevron } from '../components/icons.tsx'
import { Empty, Label, Note } from '../components/notices.tsx'
import { Page } from '../components/page.tsx'
import { ReleaseLink } from '../components/release-link.tsx'
import { Tag } from '../components/tag.tsx'
import {
  addDays,
  counted,
  dayFrom,
  isoDay,
  longDay,
  timeOfDay,
} from '../format/format.ts'
import { isPlaying, lastHeard } from '../live/connection.ts'
import { useConnection } from '../live/live-provider.tsx'
import { useSetParam } from '../routing.ts'
import type { Route } from './+types/history.ts'

const historyBefore = (before: string | null) =>
  fetchAnswer<HistoryAnswer>(
    `/api/history${before === null ? `` : `?before=${before}`}`,
  )

export const clientLoader = ({ request }: Route.ClientLoaderArgs) => {
  const to = dayIn(new URL(request.url).searchParams)
  return historyBefore(to === null ? null : isoDay(addDays(dayFrom(to), 1)))
}

/** The day jumped to, null where the address holds none */
const dayIn = (params: URLSearchParams): string | null => {
  const to = params.get(`to`)
  return to !== null && !Number.isNaN(dayFrom(to).getTime()) ? to : null
}

const History = ({ loaderData: newest }: Route.ComponentProps) => {
  const [params] = useSearchParams()
  const to = dayIn(params)
  const [isJumping, setIsJumping] = useState(false)
  const setParam = useSetParam()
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
  if (newest.played_days.length === 0) {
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
      <div className='flex flex-wrap items-center justify-between gap-2'>
        <HistoryTabs />
        <Button className={LINK} onPress={() => setIsJumping(true)}>
          Jump to a date
        </Button>
        {to === null ? null : (
          <Button className={LINK} onPress={() => setParam(`to`, null)}>
            Back to the newest
          </Button>
        )}
      </div>
      {isJumping ? (
        <Suspense>
          <JumpSheet
            playedDays={newest.played_days}
            onClose={() => setIsJumping(false)}
            onJump={day => {
              setIsJumping(false)
              setParam(`to`, day)
            }}
          />
        </Suspense>
      ) : null}
      {/* Keyed, so older days loaded under one date aren't kept under another */}
      <Timeline key={to} newest={newest} />
    </Page>
  )
}
export default History

/** Apart, because its calendar is several times the size of the rest of the page */
const JumpSheet = lazy(async () => {
  const module = await import(`../components/jump-sheet.tsx`)
  return { default: module.JumpSheet }
})

const Timeline = ({ newest }: { newest: HistoryAnswer }) => {
  const [older, setOlder] = useState<HistoryAnswer[]>([])
  const [isLoading, setIsLoading] = useState(false)
  const [hasFailed, setHasFailed] = useState(false)
  const pages = [newest, ...older]
  const before = pages.at(-1)?.before ?? null
  const { connection } = useConnection()
  const newestDay = newest.days[0]
  const newestSide =
    newestDay?.day === newest.played_days[0] ? newestDay?.sides[0] : undefined
  // A side cut off by a stop has no end either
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
  return (
    <>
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
    </>
  )
}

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
      <p className='text-sm whitespace-nowrap text-muted'>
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
  const { release } = side
  const title = release?.title ?? `Not identified`
  return (
    <Disclosure>
      <Button
        slot='trigger'
        className={`${ROW} group w-full text-left focus-ring`}
      >
        <Cover
          src={release?.cover_image ?? null}
          title={title}
          className='size-13'
        />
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
        <span className='text-right text-sm text-muted tabular-nums'>
          {isPlaying ? `Playing` : timeOfDay(side.started_at)}
          <SideTags side={side} />
        </span>
        <span className='text-muted group-aria-expanded:rotate-180'>
          <Chevron direction='down' />
        </span>
      </Button>
      <DisclosurePanel className='flex flex-col gap-2.5 pl-4'>
        <ol>
          {side.listens.map(listen => (
            <li key={listen.started_at} className={ROW}>
              <span className='w-8 font-mono text-sm text-muted'>
                {listen.position}
              </span>
              <span className='flex-1'>{listen.title ?? `Not identified`}</span>
              {listen.corrected ? <Tag>Corrected</Tag> : null}
              <span className='font-mono text-sm text-muted'>
                {timeOfDay(listen.started_at)}
              </span>
            </li>
          ))}
        </ol>
        {side.listens.some(({ corrected }) => corrected) ? (
          <p className='py-2 text-muted'>
            A corrected track was named, or its start placed, by a later
            identification.
          </p>
        ) : null}
        {side.fact === null ? null : (
          <Note>
            <Label>Fact told</Label>
            <p>{side.fact}</p>
          </Note>
        )}
        {side.suggested === null ? null : (
          <Note>
            <Label>Suggested after</Label>
            <ReleaseLink release={side.suggested.release} />
          </Note>
        )}
        {release === null ? null : (
          <Link
            to={`/collection/${release.discogs_id}`}
            className='flex min-h-11 items-center font-semibold text-ink'
          >
            Open the record
          </Link>
        )}
      </DisclosurePanel>
    </Disclosure>
  )
}

const SideTags = ({ side }: { side: SideAnswer }) => (
  <span className='flex flex-col items-end gap-1 empty:hidden'>
    {side.ended_early ? <Tag>Ended early</Tag> : null}
    {side.past_midnight ? <Tag>Past midnight</Tag> : null}
  </span>
)
