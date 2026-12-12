import { useState } from 'react'
import type { ReactNode } from 'react'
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
import { Audio } from '../components/audio.tsx'
import { BUTTON } from '../components/classes.ts'
import { Cover } from '../components/cover.tsx'
import { Icon, RECORD } from '../components/icons.tsx'
import { Label, Note, Skeleton, Spinner } from '../components/notices.tsx'
import { Page } from '../components/page.tsx'
import { ReleaseLink } from '../components/release-link.tsx'
import { Sheet } from '../components/sheet.tsx'
import { useIsWide } from '../components/use-is-wide.ts'
import { WhileHeard } from '../components/while-heard.tsx'
import { clock, longDay } from '../format/format.ts'
import { lastHeard } from '../live/connection.ts'
import { useIdle } from '../live/idle-provider.tsx'
import { useConnection } from '../live/live-provider.tsx'
import { useNow } from '../live/use-now.ts'

const Now = () => {
  const { connection } = useConnection()
  const [isAudioOpen, setIsAudioOpen] = useState(false)
  const isWide = useIsWide()
  const live = lastHeard(connection)?.live
  const audio = live?.audio
  return (
    <Page
      title='Now'
      isWide
      releaseId={live === undefined ? undefined : shownRelease(live.playing)}
      action={
        isWide || audio === undefined ? null : (
          <Button
            className='flex min-h-11 items-center gap-1.5 px-2 text-sm text-muted focus-ring'
            onPress={() => setIsAudioOpen(true)}
          >
            <Icon path='M4 10v4M8 6v12M12 3v18M16 7v10M20 10v4' size={18} />
            Audio
          </Button>
        )
      }
    >
      <WhileHeard skeleton={[`h-72`, `h-8 w-3/4`, `h-6 w-1/2`]}>
        {(live, isLive) => (
          <div className='lg:grid lg:grid-cols-[minmax(0,1fr)_18rem] lg:items-start lg:gap-12'>
            <div className='flex flex-col gap-3.5'>
              <PlayingNow live={live} isLive={isLive} />
            </div>
            {isWide ? (
              <section className='flex flex-col gap-3.5 border-l border-line pl-8'>
                <h2 className='font-display text-2xl'>Audio</h2>
                <Audio audio={live.audio} />
              </section>
            ) : null}
          </div>
        )}
      </WhileHeard>
      {isAudioOpen && !isWide && audio !== undefined ? (
        <Sheet title='Audio' onClose={() => setIsAudioOpen(false)}>
          <Audio audio={audio} />
        </Sheet>
      ) : null}
    </Page>
  )
}
export default Now

const shownRelease = (playing: LiveState[`playing`]): number | undefined => {
  switch (playing.kind) {
    case `track`:
      return playing.now_playing.release.discogs_id
    case `between_tracks`:
      return playing.after?.release.discogs_id
    case `side_ended`:
    case `record_ended`:
      return playing.ending.release.discogs_id
    case `unidentified`:
    case `nothing`:
      return undefined
  }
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
  return (
    <>
      <h2 className='font-display text-3xl'>Nothing playing</h2>
      {idle === null ? (
        <Skeleton heights={[`h-6 w-1/2`, `h-32`, `h-12`]} />
      ) : (
        <>
          {idle.last === null ? null : (
            <p className='text-muted'>
              Last: {idle.last.release.title}, {longDay(idle.last.day)}
            </p>
          )}
          {idle.suggested === null ? null : (
            <Note>
              <Label>Suggestion</Label>
              <ReleaseLink release={idle.suggested} />
            </Note>
          )}
          <PickLink after={idle.last?.release.discogs_id} />
        </>
      )}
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
    <BesideCover release={release}>
      <div className='flex flex-col items-start gap-1.5'>
        <h2 className='font-display text-3xl lg:text-4xl'>{track.title}</h2>
        <p className='font-serif text-2xl'>{release.artist}</p>
        <Link
          to={`/collection/${release.discogs_id}`}
          className='text-muted focus-ring'
        >
          {release.title}
        </Link>
        <p className='font-mono text-sm text-muted'>Track {track.position}</p>
        {settled ? null : (
          <>
            <AccentTag>Record in doubt</AccentTag>
            <p className='text-muted'>
              Another record has this performance too. This is the likelier one,
              until a track settles it.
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
    </BesideCover>
  )
}

const Between = ({
  after,
  sideEnded = false,
}: {
  after: NowPlayingSnapshot
  sideEnded?: boolean
}) => (
  <BesideCover release={after.release}>
    <div className='flex flex-col gap-1.5'>
      <h2 className='font-display text-3xl lg:text-4xl'>
        {sideEnded ? `Run-out` : `Between tracks`}
      </h2>
      <p className='font-serif text-2xl'>{after.release.artist}</p>
      <p className='text-muted'>
        After {after.track.title}, side {after.track.side}
      </p>
    </div>
    {sideEnded || after.next_track === null ? null : (
      <p>
        <span className='text-muted'>Next:</span> {after.next_track.title}
      </p>
    )}
  </BesideCover>
)

const Unnamed = ({ live: { audio } }: { live: LiveState }) => {
  const { identify, not_in_collection: unowned } = audio
  if (unowned !== null) {
    return (
      <BesideCover release={null}>
        <div className='flex flex-col items-start gap-1.5'>
          <h2 className='font-display text-3xl lg:text-4xl'>{unowned.title}</h2>
          <p className='font-serif text-2xl'>{unowned.artist}</p>
          <AccentTag>Not in your collection</AccentTag>
          <p className='text-muted'>
            If you add this record on Discogs, it is matched without another
            identification.
          </p>
        </div>
      </BesideCover>
    )
  }
  return (
    <BesideCover release={null}>
      {identify === `gave_up` ? (
        <>
          <h2 className='font-display text-3xl lg:text-4xl'>Not identified</h2>
          <p className='text-muted'>
            The identifier did not recognize this music. It is asked again later
            in the track and at the next one.
          </p>
        </>
      ) : (
        <>
          <h2 className='font-display text-3xl lg:text-4xl'>
            {audio.turntable === `playing` ? `Listening` : `Needle down`}
          </h2>
          <p className='flex items-center gap-3 text-muted'>
            <Spinner />
            {identify === `asking`
              ? `Waiting for the identifier`
              : `Identifying the record`}
          </p>
        </>
      )}
    </BesideCover>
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
    className={`${BUTTON} lg:self-start`}
  >
    Pick something else
  </Link>
)

/** What is heard beside its cover, or beside as much room where there is none,
 * so a cover comes and goes without moving the rest */
const BesideCover = ({
  release,
  children,
}: {
  release: ReleaseInfo | null
  children: ReactNode
}) => (
  <div className='flex flex-col gap-4 sm:grid sm:grid-cols-2 sm:gap-8'>
    <div className='mx-auto aspect-square w-full max-w-[50svh] sm:max-w-[70svh]'>
      {release === null ? (
        <div
          aria-hidden
          className='flex size-full items-center justify-center border border-line bg-fill text-shade-3'
        >
          <Icon path={RECORD} size={96} />
        </div>
      ) : (
        <Cover
          src={release.cover_image}
          title={release.title}
          className='size-full'
        />
      )}
    </div>
    <div className='flex min-w-0 flex-col gap-3.5'>{children}</div>
  </div>
)

const AccentTag = ({ children }: { children: string }) => (
  <span className='self-start border border-accent px-1.5 py-1 font-mono text-xs text-accent'>
    {children}
  </span>
)
