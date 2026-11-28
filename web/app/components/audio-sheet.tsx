import type { AudioState, IdentifyProgress } from '../api/answers.ts'
import { capitalized } from '../format/format.ts'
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
  </Sheet>
)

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
