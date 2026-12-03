import { useState } from 'react'
import { Button } from 'react-aria-components'
import type { IdleSlot, LiveState, PanelStatus } from '../api/answers.ts'
import { postChange } from '../api/post-change.ts'
import type { ChangeResult } from '../api/post-change.ts'
import { QUIET_BUTTON } from '../components/classes.ts'
import { Empty, Note, Warning } from '../components/notices.tsx'
import { Page } from '../components/page.tsx'
import { Tag } from '../components/tag.tsx'
import { WhileHeard } from '../components/while-heard.tsx'
import { timeOfDay } from '../format/format.ts'
import { isPlaying } from '../live/connection.ts'
import { PanelBezel } from '../panel/panel-bezel.tsx'
import { PreviewSheet } from '../panel/preview-sheet.tsx'
import { screenName, SCREENS, SLOTS } from '../panel/slots.ts'

const Panel = () => (
  <Page title='Panel' isWide>
    <WhileHeard skeleton={[`h-64`, `h-12`, `h-12`]}>
      {(live, isLive) =>
        live.panel === null ? (
          <Empty title='The panel is off'>
            <p className='text-muted'>Turn on [eink] in config.toml.</p>
          </Empty>
        ) : (
          <PanelControls live={live} panel={live.panel} isLive={isLive} />
        )
      }
    </WhileHeard>
  </Page>
)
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
              !isLive || isRecordOn || historyOff || panel.painting !== null
            }
            isPending={isSendingNext}
            onPress={() => void showNext()}
          >
            Show the next screen now
          </Button>
          {whyNotNow === null ? null : (
            <p className='text-muted'>{whyNotNow}</p>
          )}
        </div>
        <div className='flex flex-col gap-3.5'>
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
              {SLOTS.map(slot => (
                <Button
                  key={slot}
                  onPress={() => {
                    setChange(null)
                    setPreviewed(slot)
                  }}
                  className='flex min-h-15 flex-col items-start justify-between gap-1.5 border border-line bg-white px-3 py-2.5 text-left focus-ring'
                >
                  <span className='flex flex-col'>
                    <span className='font-semibold'>{SCREENS[slot].name}</span>
                    <span className='text-sm text-muted'>
                      {SCREENS[slot].about}
                    </span>
                  </span>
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
      <PanelBezel>
        {panel.showing === null ? (
          `Nothing painted yet`
        ) : failedAt === panel.painted_at ? (
          screenName(panel.showing)
        ) : (
          // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- A load failure is no interaction
          <img
            // A card's progress is repainted in part, which this doesn't follow
            src={`/api/panel/picture?at=${encodeURIComponent(panel.painted_at ?? ``)}`}
            alt={`The panel, showing ${screenName(panel.showing)}`}
            decoding='sync'
            onError={() => setFailedAt(panel.painted_at)}
            className='size-full'
          />
        )}
      </PanelBezel>
      <p className='min-h-10 font-mono text-sm text-muted'>
        {panel.painting === null
          ? panel.painted_at === null
            ? ``
            : `Painted ${timeOfDay(panel.painted_at)}. `
          : `Painting ${screenName(panel.painting)}. `}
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
