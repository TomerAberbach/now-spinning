import { maxDate, parseDate } from '@internationalized/date'
import {
  Button,
  Calendar,
  CalendarCell,
  CalendarGrid,
  CalendarGridBody,
  CalendarGridHeader,
  CalendarHeaderCell,
  Heading,
} from 'react-aria-components'
import { isoDay, longDay } from '../format/format.ts'
import { QUIET_BUTTON } from './classes.ts'
import { Sheet } from './sheet.tsx'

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
  const today = parseDate(isoDay(new Date()))
  const [newest = today] = playedDays.map(day => parseDate(day))
  const firstDay = playedDays.at(-1) ?? today.toString()
  const played = new Set(playedDays)
  return (
    <Sheet title='Jump to a date' onClose={onClose}>
      <Calendar
        aria-label='Days with a record on'
        firstDayOfWeek='mon'
        minValue={parseDate(firstDay)}
        // The browser's day may be behind the server's
        maxValue={maxDate(newest, today)}
        defaultFocusedValue={newest}
        isDateUnavailable={date => !played.has(date.toString())}
        onChange={date => onJump(date.toString())}
        className='flex flex-col gap-3.5'
      >
        <header className='flex items-center justify-between gap-3'>
          <Button
            slot='previous'
            aria-label='Earlier month'
            className={QUIET_BUTTON}
          >
            ‹
          </Button>
          <Heading level={3} className='font-display text-xl' />
          <Button slot='next' aria-label='Later month' className={QUIET_BUTTON}>
            ›
          </Button>
        </header>
        <CalendarGrid
          weekdayStyle='narrow'
          className='w-full table-fixed border-separate border-spacing-1'
        >
          <CalendarGridHeader>
            {day => (
              <CalendarHeaderCell className='font-mono text-xs font-normal text-muted'>
                {day}
              </CalendarHeaderCell>
            )}
          </CalendarGridHeader>
          <CalendarGridBody>
            {date => (
              <CalendarCell
                date={date}
                className='flex min-h-11 items-center justify-center border border-ink bg-ink text-white focus-ring data-disabled:border-line data-disabled:bg-white data-disabled:text-muted data-outside-month:hidden data-unavailable:border-line data-unavailable:bg-white data-unavailable:text-muted'
              />
            )}
          </CalendarGridBody>
        </CalendarGrid>
      </Calendar>
      <p className='text-muted'>The history begins on {longDay(firstDay)}.</p>
    </Sheet>
  )
}
