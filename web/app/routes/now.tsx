import { useState } from 'react'
import { Button } from 'react-aria-components'
import { Link } from 'react-router'
import type {
  LiveState,
  NowPlayingSnapshot,
  RecordOver,
  ReleaseInfo,
  SideOver,
  TrackPlaying,
} from '../api/answers.ts'
import { Audio, AudioSheet } from '../components/audio-sheet.tsx'
import { BUTTON, CHIP, QUIET_BUTTON } from '../components/classes.ts'
import { Cover } from '../components/cover.tsx'
import {
  Empty,
  Label,
  Note,
  Skeleton,
  Spinner,
  Warning,
} from '../components/notices.tsx'
import { Page } from '../components/page.tsx'
import { ReleaseLink } from '../components/release-link.tsx'
import { useIsWide } from '../components/use-is-wide.ts'
import { clock, isoDay, longDay, timeOfDay } from '../format/format.ts'
import { lastHeard } from '../live/connection.ts'
import { useConnection } from '../live/live-provider.tsx'
import { useIdle } from '../live/use-idle.ts'
import { useNow } from '../live/use-now.ts'

const Now = () => {
  const { connection, retry } = useConnection()
  const heard = lastHeard(connection)
  return (
    <Page title='Now' isWide>
      {connection.state === `offline` || connection.state === `stopped` ? (
        <Warning
          title={
            connection.state === `stopped`
              ? `Now Spinning isn’t listening`
              : `Can’t reach Now Spinning`
          }
        >
          <p>
            {heard === null ? `` : `Last updated at ${timeOfDay(heard.at)}. `}
            Trying again.
          </p>
          <button type='button' className={QUIET_BUTTON} onClick={retry}>
            Try now
          </button>
        </Warning>
      ) : null}
      {heard === null ? (
        connection.state === `connecting` ||
        connection.state === `reconnecting` ? (
          <Skeleton heights={[`h-72`, `h-8 w-3/4`, `h-6 w-1/2`]} />
        ) : null
      ) : (
        <Playing live={heard.live} isLive={connection.state === `live`} />
      )}
      {connection.state === `reconnecting` ? (
        <p className='flex items-center gap-3 text-muted'>
          <Spinner /> Reconnecting
        </p>
      ) : null}
    </Page>
  )
}
export default Now

const Playing = ({ live, isLive }: { live: LiveState; isLive: boolean }) => {
  const [isAudioOpen, setIsAudioOpen] = useState(false)
  const isWide = useIsWide()
  return (
    <div className='flex flex-col gap-3.5 lg:grid lg:grid-cols-[1fr_18rem] lg:items-start lg:gap-10'>
      <div className='flex flex-col gap-3.5'>
        <PlayingNow live={live} isLive={isLive} />
      </div>
      {isWide ? (
        <section className='flex flex-col gap-3.5'>
          <h2 className='font-display text-2xl'>Audio</h2>
          <Audio audio={live.audio} />
        </section>
      ) : (
        <>
          <Button
            className={`${CHIP} self-start`}
            onPress={() => setIsAudioOpen(true)}
          >
            Audio
          </Button>
          <AudioSheet
            audio={live.audio}
            isOpen={isAudioOpen}
            onOpenChange={setIsAudioOpen}
          />
        </>
      )}
    </div>
  )
}

const PlayingNow = ({ live, isLive }: { live: LiveState; isLive: boolean }) => {
  const { audio, playing } = live
  switch (playing.kind) {
    case `track`:
      return audio.turntable === `silence` ? (
        <Between after={playing.now_playing} />
      ) : (
        <Track playing={playing} isLive={isLive} />
      )
    case `between_tracks`:
      return playing.after === null ? (
        <Unnamed live={live} />
      ) : (
        <Between after={playing.after} sideEnded={playing.side_ended} />
      )
    case `unidentified`:
      return <Unnamed live={live} />
    case `side_ended`:
    case `record_ended`:
      return <Ended playing={playing} />
    case `nothing`:
      return <Idle />
  }
}

/** The last record and what to put on, as last suggested or as ranked now */
const Idle = () => {
  const idle = useIdle()
  const last = idle?.last ?? null
  return (
    <>
      <h2 className='font-display text-3xl'>Nothing playing</h2>
      {last === null ? null : (
        <p className='text-muted'>
          Last: {last.title}, {longDay(isoDay(new Date(last.started_at)))}
        </p>
      )}
      {idle?.suggested ? (
        <Note>
          <Label>Suggestion</Label>
          <ReleaseLink release={idle.suggested} />
        </Note>
      ) : null}
      <PickLink after={last?.discogs_id ?? undefined} />
    </>
  )
}

const Track = ({
  playing,
  isLive,
}: {
  playing: TrackPlaying
  isLive: boolean
}) => {
  const now = useNow(isLive)
  const { release, track, next_track: next, settled } = playing.now_playing
  const elapsedMs = Math.max(0, now - Date.parse(playing.started_at))
  const durationMs = track.duration_ms
  const shownMs =
    durationMs === null ? elapsedMs : Math.min(elapsedMs, durationMs)
  return (
    <div className='flex flex-col gap-3.5 sm:grid sm:grid-cols-2 sm:gap-8'>
      <Art release={release} />
      <div className='flex flex-col gap-3.5'>
        <div className='flex flex-col gap-1'>
          <h2 className='font-display text-3xl'>{track.title}</h2>
          <p className='font-serif text-2xl'>{release.artist}</p>
          <Link
            to={`/collection/${release.discogs_id}`}
            className='font-mono text-sm text-muted'
          >
            {release.title} · {track.position}
          </Link>
          {settled ? null : (
            <>
              <Tag>Record in doubt</Tag>
              <p className='text-muted'>
                Another record has this performance too. This is the likelier
                one, until a track settles it.
              </p>
            </>
          )}
        </div>
        {durationMs === null ? null : (
          <progress
            aria-label='Position'
            max={durationMs}
            value={shownMs}
            className='h-1.5 w-full appearance-none bg-line [&::-moz-progress-bar]:bg-ink [&::-webkit-progress-bar]:bg-line [&::-webkit-progress-value]:bg-ink'
          />
        )}
        <p className='flex justify-between font-mono text-sm text-muted'>
          <span>{clock(shownMs)}</span>
          {durationMs === null ? null : <span>{clock(durationMs)}</span>}
        </p>
        <p>
          {next === null ? (
            `The record ends with this track`
          ) : (
            <>
              <span className='text-muted'>Next:</span> {next.title}
              {next.side === track.side ? `` : `, on side ${next.side}`}
            </>
          )}
        </p>
      </div>
    </div>
  )
}

const Between = ({
  after,
  sideEnded = false,
}: {
  after: NowPlayingSnapshot
  sideEnded?: boolean
}) => (
  <>
    <Art release={after.release} />
    <div className='flex flex-col gap-1'>
      <h2 className='font-display text-3xl'>
        {sideEnded ? `Run-out` : `Between tracks`}
      </h2>
      <p className='font-serif text-2xl'>
        After {after.track.title}, side {after.track.side}
      </p>
    </div>
    {sideEnded || after.next_track === null ? null : (
      <p>
        <span className='text-muted'>Next:</span> {after.next_track.title}
      </p>
    )}
  </>
)

const Unnamed = ({ live: { audio } }: { live: LiveState }) => {
  const { identify, not_in_collection: unowned } = audio
  if (unowned !== null) {
    return (
      <div className='flex flex-col items-start gap-1'>
        <h2 className='font-display text-3xl'>{unowned.title}</h2>
        <p className='font-serif text-2xl'>{unowned.artist}</p>
        <Tag>Not in your collection</Tag>
        <p className='text-muted'>
          If you add this record on Discogs, it is matched without another
          identification.
        </p>
      </div>
    )
  }
  return identify === `gave_up` ? (
    <Empty title='Not identified'>
      <p className='text-muted'>
        The identifier did not recognize this music. It is asked again at the
        next track.
      </p>
    </Empty>
  ) : (
    <Empty title={audio.turntable === `playing` ? `Listening` : `Needle down`}>
      <p className='flex items-center gap-3 text-muted'>
        <Spinner />
        {identify === `asking`
          ? `Waiting for the identifier`
          : `Identifying the record`}
      </p>
    </Empty>
  )
}

const Ended = ({ playing }: { playing: SideOver | RecordOver }) => {
  const { ending } = playing
  return (
    <>
      <div className='flex items-center gap-3'>
        <Cover
          src={ending.release.cover_image}
          title={ending.release.title}
          className='size-24'
        />
        <div className='flex min-w-0 flex-col gap-1'>
          <h2 className='font-display text-2xl'>
            {playing.kind === `side_ended`
              ? `Side ${ending.side} ended`
              : `Record ended`}
          </h2>
          <p className='text-muted'>{ending.release.title}</p>
        </div>
      </div>
      {ending.fact === null ? null : (
        <Note>
          <Label>Fact</Label>
          <p className='font-serif text-2xl'>{ending.fact.text}</p>
        </Note>
      )}
      {ending.suggestion === null ? null : (
        <Note>
          <Label>
            {playing.kind === `side_ended`
              ? `If you don’t flip it`
              : `Suggestion`}
          </Label>
          <ReleaseLink release={ending.suggestion.release} />
        </Note>
      )}
      <PickLink after={ending.release.discogs_id} />
    </>
  )
}

const PickLink = ({ after }: { after?: number }) => (
  <Link
    to={after === undefined ? `/pick` : `/pick?after=${after}`}
    className={BUTTON}
  >
    Pick something else
  </Link>
)

const Art = ({ release }: { release: ReleaseInfo }) => (
  <Cover
    src={release.cover_image}
    title={release.title}
    className='aspect-square w-full'
  />
)

const Tag = ({ children }: { children: string }) => (
  <span className='self-start border border-accent px-1.5 py-1 font-mono text-xs text-accent'>
    {children}
  </span>
)
