import type { AudioState, IdentifyProgress } from '../api/answers.ts'
import { capitalized } from '../format/format.ts'
import { levelHeight, levelsPath } from '../live/levels.ts'
import { useLevels } from '../live/live-provider.tsx'
import { useNow } from '../live/use-now.ts'
import { ROW } from './classes.ts'
import { Sheet } from './sheet.tsx'

export const AudioSheet = ({
  audio,
  isOpen,
  onOpenChange,
}: {
  audio: AudioState
  isOpen: boolean
  onOpenChange: (isOpen: boolean) => void
}) => (
  <Sheet title='Audio' isOpen={isOpen} onOpenChange={onOpenChange}>
    <Audio audio={audio} />
  </Sheet>
)

export const Audio = ({ audio }: { audio: AudioState }) => (
  <>
    <dl>
      <Row term='Turntable'>
        {capitalized(audio.turntable.replaceAll(`_`, ` `))}
      </Row>
      <Row term='Level'>{dbfs(audio.level_dbfs)}</Row>
      <Row term='Noise floor'>{dbfs(audio.floor_dbfs)}</Row>
      <Row term='Last identify'>
        {audio.identify === null ? `Not asked yet` : IDENTIFY[audio.identify]}
      </Row>
      {audio.dropped_blocks > 0 ? (
        <Row term='Dropped blocks'>{`${audio.dropped_blocks} since start`}</Row>
      ) : null}
    </dl>
    <LevelGraph floor={audio.floor_dbfs} />
  </>
)

const WIDTH = 350
const HEIGHT = 110

const LevelGraph = ({ floor }: { floor: number | null }) => {
  const levels = useLevels()
  const now = useNow()
  const newest = levels.at(-1)
  if (newest === undefined) {
    return (
      <p className='text-muted'>
        No levels yet. Where they stay missing, turn on [journal] levels in
        config.toml.
      </p>
    )
  }
  return (
    <>
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className='w-full overflow-hidden border border-line bg-white fill-none'
      >
        <title>The level over the last minute, above the noise floor</title>
        <path
          d={levelsPath(levels, Math.max(now, newest.at), WIDTH, HEIGHT)}
          className='stroke-ink'
          strokeWidth='2'
        />
        {floor === null ? null : (
          <path
            d={`M0 ${levelHeight(floor, HEIGHT)}H${WIDTH}`}
            className='stroke-accent'
            strokeWidth='2'
            strokeDasharray='6 5'
          />
        )}
      </svg>
      <p className='font-mono text-sm text-muted'>
        Last 60 s. Dashes are the noise floor.
      </p>
    </>
  )
}

const Row = ({ term, children }: { term: string; children: string }) => (
  <div className={ROW}>
    <dt className='flex-1'>{term}</dt>
    <dd className='font-semibold'>{children}</dd>
  </div>
)

const dbfs = (level: number | null): string =>
  level === null ? `Not measured` : `${level.toFixed(0)} dBFS`

const IDENTIFY: Record<IdentifyProgress, string> = {
  asking: `Asking`,
  accepted: `Recognized`,
  rejected: `Not trusted`,
  not_in_collection: `Not in collection`,
  unrecognized: `Unrecognized`,
  refused: `Refused`,
  no_answer: `No answer`,
  gave_up: `Gave up`,
}
