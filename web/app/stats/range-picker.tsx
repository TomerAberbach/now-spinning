import { useState } from 'react'
import { Button, ToggleButton, ToggleButtonGroup } from 'react-aria-components'
import { BUTTON, INPUT, SEGMENT, SEGMENTS } from '../components/classes.ts'
import { Sheet } from '../components/sheet.tsx'
import { isoDay } from '../format/format.ts'
import { useChosenParams } from '../routing.ts'

const YEAR = `year`
const PRESETS = [
  { id: `30`, text: `30 days` },
  { id: YEAR, text: `Year` },
  { id: `all`, text: `All` },
] as const
const CUSTOM = `custom`

/** Chooses the days a page counts over, kept in its address */
export const RangePicker = ({
  first,
  last,
}: {
  first: string
  last: string
}) => {
  const [params, changeParams] = useChosenParams()
  const [isOpen, setIsOpen] = useState(false)
  const isCustom = params.has(`first`) || params.has(`last`)
  const chosen = isCustom ? CUSTOM : (params.get(`days`) ?? YEAR)
  return (
    <>
      <ToggleButtonGroup
        aria-label='Days counted'
        selectionMode='single'
        selectedKeys={[chosen]}
        onSelectionChange={keys => {
          const [key = chosen] = keys
          if (key === CUSTOM || key === chosen) {
            setIsOpen(chosen === CUSTOM || key === CUSTOM)
          } else {
            changeParams({
              first: null,
              last: null,
              days: key === YEAR ? null : String(key),
            })
          }
        }}
        className={SEGMENTS}
      >
        {[...PRESETS, { id: CUSTOM, text: `Custom` }].map(({ id, text }) => (
          <ToggleButton key={id} id={id} className={SEGMENT}>
            {text}
          </ToggleButton>
        ))}
      </ToggleButtonGroup>
      {isOpen ? (
        <CustomRange
          first={first}
          last={last}
          onClose={() => setIsOpen(false)}
          onApply={range => {
            changeParams({ days: null, ...range })
            setIsOpen(false)
          }}
        />
      ) : null}
    </>
  )
}

const CustomRange = ({
  first,
  last,
  onClose,
  onApply,
}: {
  first: string
  last: string
  onClose: () => void
  onApply: (range: { first: string; last: string }) => void
}) => {
  const [from, setFrom] = useState(first)
  const [to, setTo] = useState(last)
  const isBackward = to < from
  return (
    <Sheet title='Custom days' onClose={onClose}>
      <DateInput label='From' value={from} onChange={setFrom} />
      <DateInput label='To' value={to} onChange={setTo} />
      {isBackward ? (
        <p role='alert' className='text-accent'>
          To must be on or after From
        </p>
      ) : null}
      <Button
        className={BUTTON}
        isDisabled={isBackward || from === `` || to === ``}
        onPress={() => onApply({ first: from, last: to })}
      >
        Apply
      </Button>
    </Sheet>
  )
}

const DateInput = ({
  label,
  value,
  onChange,
}: {
  label: string
  value: string
  onChange: (value: string) => void
}) => (
  <label className='flex flex-col gap-1'>
    {label}
    <input
      type='date'
      max={isoDay(new Date())}
      aria-label={label}
      value={value}
      onChange={event => onChange(event.target.value)}
      className={INPUT}
    />
  </label>
)
