import { useState } from 'react'
import type { TraceAnswer, TracesAnswer } from '../api/answers.ts'
import { CHIP } from '../components/classes.ts'
import { Empty, Note } from '../components/notices.tsx'
import { tracePath } from './geometry.ts'
import { partProps } from './parts.tsx'
import { Select } from './select.tsx'

const WIDTH = 350
const LINE_STEP = 30
const LINE_HEIGHT = 42

export const Traces = ({ answer: { traces } }: { answer: TracesAnswer }) => {
  const [chosen, setChosen] = useState(0)
  const trace = traces[chosen]
  return trace === undefined ? (
    <Empty title='No trace to draw'>
      <p className='text-muted'>
        No kept journal holds a record’s levels. Turn on [journal] and its
        levels in config.toml.
      </p>
    </Empty>
  ) : (
    <>
      <Select
        label='Record'
        className={CHIP}
        options={traces.map(({ title }, at) => ({
          id: String(at),
          text: title,
        }))}
        chosen={String(chosen)}
        onChoose={id => setChosen(Number(id))}
      />
      <Trace key={chosen} trace={trace} />
    </>
  )
}

const Trace = ({ trace: { tracks } }: { trace: TraceAnswer }) => {
  const [tapped, setTapped] = useState<string | null>(null)
  const track = tracks.find(({ position }) => position === tapped)
  return (
    <>
      <svg
        viewBox={`0 0 ${WIDTH} ${LINE_HEIGHT + tracks.length * LINE_STEP}`}
        className='w-full'
      >
        <title>A line a track, rising with its level</title>
        {tracks.map(({ position, title, line }, at) => {
          const baseline = LINE_HEIGHT + at * LINE_STEP
          return (
            <path
              key={position}
              d={
                line === null
                  ? `M0 ${baseline}H${WIDTH}`
                  : tracePath(line, WIDTH, baseline, LINE_HEIGHT)
              }
              {...partProps(`${position} ${title}`, tapped === position, () =>
                setTapped(position),
              )}
              className={`cursor-pointer fill-paper outline-none ${tapped === position ? `stroke-accent [stroke-width:3]` : line === null ? `stroke-line` : `stroke-ink`} focus-visible:stroke-accent`}
            />
          )
        })}
      </svg>
      {track === undefined ? null : (
        <Note title={`${track.position} ${track.title}`}>
          <p className='text-muted'>{heardText(track.line)}</p>
        </Note>
      )}
    </>
  )
}

const heardText = (line: { start: number; end: number } | null): string => {
  if (line === null) {
    return `Not heard`
  }
  return line.start === 0 && line.end === 1
    ? `Heard whole`
    : `Heard from ${Math.round(100 * line.start)}% to ${Math.round(100 * line.end)}% of it`
}
