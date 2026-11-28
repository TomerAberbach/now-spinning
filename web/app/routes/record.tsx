import { Link } from 'react-router'
import type {
  PersonnelAnswer,
  ReleaseAnswer,
  TrackAnswer,
} from '../api/answers.ts'
import { fetchAnswer, isNotFound } from '../api/fetch-answer.ts'
import { QUIET_BUTTON, ROW } from '../components/classes.ts'
import { Cover } from '../components/cover.tsx'
import { Empty } from '../components/notices.tsx'
import { Page } from '../components/page.tsx'
import { clock, counted, dayOf } from '../format/format.ts'
import { useNow } from '../live/use-now.ts'
import type { Route } from './+types/record.ts'

export const clientLoader = ({ params }: Route.ClientLoaderArgs) =>
  fetchAnswer<ReleaseAnswer>(`/api/collection/${params.id}`)

const Record = ({ loaderData: release }: Route.ComponentProps) => {
  const { summary, tracks, companies, played_at: playedAt } = release
  return (
    <Page title='Record'>
      <div className='flex gap-3'>
        <Cover
          src={summary.cover_image}
          title={summary.title}
          className='size-32 sm:size-56'
        />
        <div className='flex min-w-0 flex-col gap-1'>
          <h2 className='font-display text-2xl sm:text-4xl'>{summary.title}</h2>
          <p className='text-muted'>{summary.artist}</p>
          <p className='font-mono text-sm text-muted'>
            {[
              summary.original_year,
              release.year === null || release.year === summary.original_year
                ? null
                : `pressed ${release.year}`,
              [...summary.genres, ...summary.styles].join(`, `),
            ]
              .filter(Boolean)
              .join(` · `)}
          </p>
        </div>
      </div>
      <Plays playedAt={playedAt} />
      {sidesOf(tracks).map(([side, sideTracks]) => (
        <section key={side}>
          <Heading>{side === `` ? `Tracks` : `Side ${side}`}</Heading>
          <ol>
            {sideTracks.map(track => (
              <li key={track.position + track.title} className={ROW}>
                <span className='w-8 font-mono text-sm text-muted'>
                  {track.position}
                </span>
                <span className='flex-1'>
                  {track.title}
                  {track.artists.length === 0 ? null : (
                    <span className='block text-muted'>
                      {track.artists.join(`, `)}
                    </span>
                  )}
                </span>
                <span className='font-mono text-sm text-muted'>
                  {track.duration_ms === null ? `` : clock(track.duration_ms)}
                </span>
              </li>
            ))}
          </ol>
        </section>
      ))}
      <section>
        <Heading>Credits</Heading>
        <Pairs
          pairs={creditsIn(tracks)}
          empty='Discogs lists no personnel for this record.'
        />
      </section>
      <section>
        <Heading>Made by</Heading>
        <Pairs
          pairs={companies.map(({ name, role }) => [name, role])}
          empty='Discogs lists no companies for this record.'
        />
      </section>
    </Page>
  )
}
export default Record

export const ErrorBoundary = ({ error }: Route.ErrorBoundaryProps) => {
  if (!isNotFound(error)) {
    throw error
  }
  return (
    <Page title='Record'>
      <Empty title='No such record'>
        <p className='text-muted'>The collection doesn’t hold it.</p>
        <Link to='/collection' className={QUIET_BUTTON}>
          Browse the collection
        </Link>
      </Empty>
    </Page>
  )
}

const Heading = ({ children }: { children: string }) => (
  <h3 className='pt-2 font-display text-2xl'>{children}</h3>
)

const Plays = ({ playedAt }: { playedAt: readonly string[] }) => {
  const last = playedAt.at(-1)
  return last === undefined ? (
    <p className='text-muted'>No play since the history began.</p>
  ) : (
    <section className='flex flex-col gap-2'>
      <Heading>Plays</Heading>
      <p>
        {counted(playedAt.length, `play`)}, the last on {dayOf(last)}
      </p>
      <PlayMarks playedAt={playedAt} />
    </section>
  )
}

/** A mark a play, along the time since the first */
const PlayMarks = ({ playedAt }: { playedAt: readonly string[] }) => {
  const times = playedAt.map(at => Date.parse(at))
  const first = times[0] ?? 0
  const now = useNow(false)
  const span = Math.max(1, now - first)
  return (
    // eslint-disable-next-line jsx-a11y/prefer-tag-over-role -- Drawn here
    <svg
      role='img'
      aria-label={`${counted(playedAt.length, `play`)} since ${dayOf(new Date(first))}`}
      viewBox='0 0 350 40'
      className='w-full'
    >
      <path d='M2 30H348' className='stroke-line' />
      {times.map(time => (
        <path
          key={time}
          d={`M${2 + (346 * (time - first)) / span} 10V30`}
          className='stroke-ink'
          strokeWidth='4'
        />
      ))}
    </svg>
  )
}

const Pairs = ({
  pairs,
  empty,
}: {
  pairs: readonly (readonly [string, string])[]
  empty: string
}) =>
  pairs.length === 0 ? (
    <p className='text-muted'>{empty}</p>
  ) : (
    <dl>
      {pairs.map(([name, role]) => (
        <div key={`${name} ${role}`} className={ROW}>
          <dt className='flex-1'>{name}</dt>
          <dd className='text-right text-muted'>{role}</dd>
        </div>
      ))}
    </dl>
  )

const sidesOf = (
  tracks: readonly TrackAnswer[],
): [side: string, tracks: TrackAnswer[]][] => [
  ...Map.groupBy(tracks, ({ side }) => side),
]

const creditsIn = (
  tracks: readonly TrackAnswer[],
): [name: string, roles: string][] => {
  const people = Map.groupBy(
    tracks.flatMap(({ personnel }) => personnel),
    ({ name }: PersonnelAnswer) => name,
  )
  return [...people].map(([name, credits]) => [
    name,
    [...new Set(credits.map(({ role }) => role))].join(`, `),
  ])
}
