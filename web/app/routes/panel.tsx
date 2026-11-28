import { useState } from 'react'
import { Button } from 'react-aria-components'
import type { IdleSlot, LiveState, PanelStatus } from '../api/answers.ts'
import { postChange } from '../api/post-change.ts'
import type { ChangeResult } from '../api/post-change.ts'
import { QUIET_BUTTON } from '../components/classes.ts'
import {
  Empty,
  Note,
  Skeleton,
  Spinner,
  Warning,
} from '../components/notices.tsx'
import { Page } from '../components/page.tsx'
import { Tag } from '../components/tag.tsx'
import { timeOfDay } from '../format/format.ts'
import { isPlaying, lastHeard } from '../live/connection.ts'
import { useConnection } from '../live/live-provider.tsx'
import { PreviewSheet } from '../panel/preview-sheet.tsx'
import { screenName, SLOTS } from '../panel/slots.ts'

const Panel = () => {
  const { connection } = useConnection()
  const heard = lastHeard(connection)
  return (
    <Page title='Panel' isWide>
      {heard === null ? (
        connection.state === `connecting` ? (
          <Skeleton heights={[`h-64`, `h-12`, `h-12`]} />
        ) : (
          <Empty title='Can’t reach Now Spinning' />
        )
      ) : heard.live.panel === null ? (
        <Empty title='The panel is off'>
          <p className='text-muted'>Turn on [eink] in config.toml.</p>
        </Empty>
      ) : (
        <PanelControls
          live={heard.live}
          panel={heard.live.panel}
          isLive={connection.state === `live`}
        />
      )}
    </Page>
  )
}
export default Panel

type Change = { name: string; result: ChangeResult }

const PanelControls = ({
  live,
  panel,
  isLive,
}: {
  live: LiveState
  panel: PanelStatus
  isLive: boolean
}) => {
  const [previewed, setPreviewed] = useState<IdleSlot | null>(null)
  const [change, setChange] = useState<Change | null>(null)
  const isRecordOn = isPlaying(live)
  const [isSendingNext, setIsSendingNext] = useState(false)
  const showNext = async () => {
    setIsSendingNext(true)
    const result = await postChange(`/api/panel/next`)
    setIsSendingNext(false)
    setChange({ name: `The next screen`, result })
  }
  const whyNotNow = isRecordOn
    ? `A record is playing. You can queue a screen for when it ends.`
    : null
  const historyOff = panel.next_slot === null
  return (
    <>
      <div className='grid gap-3.5 sm:grid-cols-2 sm:gap-8'>
        <div className='flex flex-col gap-3.5'>
          <Picture panel={panel} />
          <Queue
            panel={panel}
            isPlaying={isRecordOn}
            isLive={isLive}
            onCanceled={result => setChange({ name: `Canceling`, result })}
          />
          <Button
            className={QUIET_BUTTON}
            isDisabled={
              !isLive ||
              isSendingNext ||
              isRecordOn ||
              historyOff ||
              panel.painting !== null
            }
            onPress={() => void showNext()}
          >
            Show the next screen now
          </Button>
          {whyNotNow === null ? null : (
            <p className='text-muted'>{whyNotNow}</p>
          )}
        </div>
        <div className='flex flex-col gap-3.5'>
          {panel.painting === null ? null : (
            <Note>
              <p className='flex items-center gap-3 font-semibold'>
                <Spinner /> Painting {screenName(panel.painting)}
              </p>
            </Note>
          )}
          {panel.failed ? (
            <Warning title='The panel failed to paint'>
              <p>The journal has the reason.</p>
            </Warning>
          ) : null}
          {change === null ? null : <Outcome change={change} />}
          {historyOff ? (
            <Note title='The history is off'>
              <p className='text-muted'>
                The screens are drawn from the listening history. Turn on
                [history] in config.toml.
              </p>
            </Note>
          ) : (
            <div className='grid grid-cols-2 gap-2.5 lg:grid-cols-3'>
              {SLOTS.map(({ slot, name }) => (
                <Button
                  key={slot}
                  onPress={() => {
                    setChange(null)
                    setPreviewed(slot)
                  }}
                  className='flex min-h-15 flex-col items-start justify-between gap-1.5 border border-line bg-white px-3 py-2.5 text-left focus-ring'
                >
                  {name}
                  <Badge slot={slot} panel={panel} />
                </Button>
              ))}
            </div>
          )}
        </div>
      </div>
      {previewed === null ? null : (
        <PreviewSheet
          slot={previewed}
          queued={panel.queued}
          whyNotNow={whyNotNow}
          isLive={isLive}
          onClose={() => setPreviewed(null)}
          onChanged={result => {
            setChange({ name: screenName(previewed), result })
            // Another sheet may be open by the time it is answered
            setPreviewed(current => (current === previewed ? null : current))
          }}
        />
      )}
    </>
  )
}

const Picture = ({ panel }: { panel: PanelStatus }) => {
  const [failedAt, setFailedAt] = useState<string | null>(null)
  return (
    <>
      {panel.showing === null || failedAt === panel.painted_at ? (
        <div className='flex aspect-[960/680] items-center justify-center border-8 border-frame bg-white text-muted'>
          {panel.showing === null
            ? `Nothing painted yet`
            : screenName(panel.showing)}
        </div>
      ) : (
        // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- A load failure is no interaction
        <img
          // A card's progress is repainted in part, which this doesn't follow
          key={panel.painted_at}
          src={`/api/panel/picture?at=${encodeURIComponent(panel.painted_at ?? ``)}`}
          alt={`The panel, showing ${screenName(panel.showing)}`}
          onError={() => setFailedAt(panel.painted_at)}
          className='w-full border-8 border-frame bg-white'
        />
      )}
      <p className='font-mono text-sm text-muted'>
        {panel.painted_at === null
          ? ``
          : `Painted ${timeOfDay(panel.painted_at)}. `}
        {panel.next_slot === null || panel.moves_at === null
          ? ``
          : `Next: ${screenName(panel.queued ?? panel.next_slot)}, about ${timeOfDay(panel.moves_at)}`}
      </p>
    </>
  )
}

const Queue = ({
  panel: { queued, moves_at: movesAt },
  isPlaying,
  isLive,
  onCanceled,
}: {
  panel: PanelStatus
  isPlaying: boolean
  isLive: boolean
  onCanceled: (result: ChangeResult) => void
}) =>
  queued === null ? null : (
    <Note title={`Up next: ${screenName(queued)}`}>
      <p className='text-muted'>
        {isPlaying
          ? `Once this record’s screens come down`
          : movesAt === null
            ? `At the panel’s next move`
            : `About ${timeOfDay(movesAt)}`}
      </p>
      <Button
        className={QUIET_BUTTON}
        isDisabled={!isLive}
        onPress={() => void postChange(`/api/panel/unqueue`).then(onCanceled)}
      >
        Cancel
      </Button>
    </Note>
  )

const Badge = ({ slot, panel }: { slot: IdleSlot; panel: PanelStatus }) => {
  const text =
    panel.showing === slot
      ? `On the panel`
      : panel.queued === slot
        ? `Up next`
        : panel.next_slot === slot && panel.queued === null
          ? `Next`
          : null
  return text === null ? null : <Tag>{text}</Tag>
}

const Outcome = ({ change: { name, result } }: { change: Change }) => {
  switch (result.state) {
    case `done`:
      return null
    case `refused`:
      return (
        <Warning title={`${name}: not done`}>
          <p>{result.detail}</p>
        </Warning>
      )
    case `unanswered`:
      return (
        <Warning title='No answer'>
          <p>
            {name} may have gone through. Look at the panel before trying it
            again.
          </p>
        </Warning>
      )
  }
}
