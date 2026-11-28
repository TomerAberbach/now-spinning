import { useState } from 'react'
import { Button } from 'react-aria-components'
import { isoDay, longDay } from '../format/format.ts'
import { monthAfter, monthOf, monthText, weeksOf } from '../format/month.ts'
import { QUIET_BUTTON } from './classes.ts'
import { Sheet } from './sheet.tsx'

const WEEKDAYS = [`M`, `T`, `W`, `T`, `F`, `S`, `S`]

/** A calendar of the days with a record on */
export const JumpSheet = ({
  playedDays,
  onClose,
  onJump,
}: {
  /** Newest first */
  playedDays: readonly string[]
  onClose: () => void
  onJump: (day: string) => void
}) => {
  const today = isoDay(new Date())
  const firstDay = playedDays.at(-1) ?? today
  const [month, setMonth] = useState(() => monthOf(playedDays[0] ?? today))
  const played = new Set(playedDays)
  return (
    <Sheet title='Jump to a date' isOpen onOpenChange={onClose}>
      <div className='flex items-center justify-between gap-3'>
        <Button
          aria-label='Earlier month'
          className={QUIET_BUTTON}
          isDisabled={month <= monthOf(firstDay)}
          onPress={() => setMonth(monthAfter(month, -1))}
        >
          ‹
        </Button>
        <h3 className='font-display text-xl'>{monthText(month)}</h3>
        <Button
          aria-label='Later month'
          className={QUIET_BUTTON}
          isDisabled={month >= monthOf(today)}
          onPress={() => setMonth(monthAfter(month, 1))}
        >
          ›
        </Button>
      </div>
      <div className='grid grid-cols-7 gap-1'>
        {WEEKDAYS.map((weekday, at) => (
          <span
            key={at}
            aria-hidden
            className='text-center font-mono text-xs text-muted'
          >
            {weekday}
          </span>
        ))}
        {weeksOf(month).map((day, at) =>
          day === null ? (
            <span key={`before ${at}`} />
          ) : (
            <Button
              key={day}
              aria-label={longDay(day)}
              isDisabled={!played.has(day)}
              onPress={() => onJump(day)}
              className='flex min-h-11 items-center justify-center border border-ink bg-ink text-white focus-ring disabled:border-line disabled:bg-white disabled:text-muted'
            >
              {Number(day.slice(8))}
            </Button>
          ),
        )}
      </div>
      <p className='text-muted'>The history begins on {longDay(firstDay)}.</p>
    </Sheet>
  )
}
