import { useEffect, useRef, useState } from 'react'
import { Button } from 'react-aria-components'
import { useRevalidator } from 'react-router'
import type {
  CollectionAnswer,
  Renewable,
  RenewalStatus,
} from '../api/answers.ts'
import { fetchAnswer } from '../api/fetch-answer.ts'
import { postChange } from '../api/post-change.ts'
import type { ChangeResult } from '../api/post-change.ts'
import { QUIET_BUTTON } from '../components/classes.ts'
import { Note, Spinner, Warning } from '../components/notices.tsx'
import { Page } from '../components/page.tsx'
import { WhileHeard } from '../components/while-heard.tsx'
import { counted, dayOf, timeOfDay, waitText } from '../format/format.ts'
import { lastHeard } from '../live/connection.ts'
import { useConnection } from '../live/live-provider.tsx'
import { useNow } from '../live/use-now.ts'
import type { Route } from './+types/data.ts'

export const clientLoader = () =>
  fetchAnswer<CollectionAnswer>(`/api/collection`)

const Data = ({
  loaderData: { releases, fetched_at: fetchedAt },
}: Route.ComponentProps) => {
  const { connection } = useConnection()
  const revalidator = useRevalidator()
  const lastFinish = lastHeard(connection)?.live.renewals.collection?.last?.at
  const finishedAt = lastFinish === undefined ? 0 : Date.parse(lastFinish)
  const [openedAt] = useState(() => Date.now())
  const loadedAt = useRef(openedAt)
  useEffect(() => {
    if (finishedAt > loadedAt.current) {
      loadedAt.current = finishedAt
      void revalidator.revalidate()
    }
  }, [finishedAt, revalidator])
  return (
    <Page title='Data' hasHeading>
      <WhileHeard skeleton={[`h-40`, `h-40`, `h-40`]}>
        {(live, isLive) =>
          RENEWABLES.map(({ name, title, action, off }) => (
            <Renewal
              key={name}
              name={name}
              title={title}
              action={action}
              off={off}
              status={live.renewals[name]}
              isLive={isLive}
              summary={
                name === `collection`
                  ? `${counted(releases.length, `record`)}${fetchedAt === null ? `` : ` · fetched ${dayOf(fetchedAt)}, ${timeOfDay(fetchedAt)}`}`
                  : null
              }
            />
          ))
        }
      </WhileHeard>
      <Note title='Observed lengths'>
        <p className='text-muted'>
          Measured from your playing, so they can’t be fetched again.
        </p>
      </Note>
      <p className='text-muted'>
        This application uses Discogs’ API but is not affiliated with, sponsored
        or endorsed by Discogs. ‘Discogs’ is a trademark of Zink Media, LLC.
      </p>
    </Page>
  )
}
export default Data

const RENEWABLES: readonly {
  name: Renewable
  title: string
  action: string
  off: string
}[] = [
  {
    name: `collection`,
    title: `Discogs collection`,
    action: `Fetch everything again`,
    off: `Not available`,
  },
  {
    name: `works`,
    title: `MusicBrainz works and lengths`,
    action: `Learn again`,
    off: `[musicbrainz] is off in config.toml.`,
  },
  {
    name: `places`,
    title: `Company places`,
    action: `Look up again`,
    off: `[eink] and [facts] are both off in config.toml.`,
  },
]

const Renewal = ({
  name,
  title,
  action,
  off,
  status,
  isLive,
  summary,
}: {
  name: Renewable
  title: string
  action: string
  /** Why there is nothing to renew */
  off: string
  status: RenewalStatus | undefined
  isLive: boolean
  summary: string | null
}) => {
  const [result, setResult] = useState<ChangeResult | null>(null)
  const now = useNow()
  if (status === undefined) {
    return (
      <Note title={title}>
        <p className='text-muted'>{off}</p>
      </Note>
    )
  }
  const waitMs =
    status.available_at === null ? 0 : Date.parse(status.available_at) - now
  const failed = status.last !== null && status.last.error !== null
  const Box = failed && status.running === null ? Warning : Note
  return (
    <Box title={title}>
      {summary === null ? null : <p className='text-muted'>{summary}</p>}
      {status.running === null ? (
        <Last status={status} />
      ) : (
        <p className='flex items-center gap-3'>
          <Spinner />
          {status.running.done}
          {status.running.total === null
            ? ` done`
            : ` of ${status.running.total}`}
        </p>
      )}
      <Button
        className={`${QUIET_BUTTON} sm:self-start`}
        isDisabled={!isLive || status.running !== null || waitMs > 0}
        onPress={() => void postChange(`/api/renewals/${name}`).then(setResult)}
      >
        {action}
      </Button>
      {waitMs > 0 && status.running === null ? (
        <p className='text-muted'>Available again in {waitText(waitMs)}</p>
      ) : null}
      {result?.state === `refused` ? (
        <p role='alert'>Not renewed: {result.detail}</p>
      ) : null}
      {result?.state === `unanswered` ? (
        <p role='alert'>Now Spinning didn’t answer. It may have started.</p>
      ) : null}
    </Box>
  )
}

const Last = ({ status: { last } }: { status: RenewalStatus }) => {
  if (last === null) {
    return <p className='text-muted'>Not run since Now Spinning started</p>
  }
  return last.error === null ? (
    <p>Finished at {timeOfDay(last.at)}</p>
  ) : (
    <p>
      Failed at {timeOfDay(last.at)}: {last.error}. What was there before is
      still used.
    </p>
  )
}
