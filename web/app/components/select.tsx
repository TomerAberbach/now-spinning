import { Chevron } from './icons.tsx'

export const Select = ({
  label,
  options,
  chosen,
  onChoose,
}: {
  label: string
  options: readonly { id: string; text: string }[]
  chosen: string
  onChoose: (id: string) => void
}) => (
  <label className='flex min-w-0 items-center gap-2 self-start text-sm whitespace-nowrap text-muted'>
    {label}
    <span className='relative flex min-w-0 items-center'>
      <select
        value={chosen}
        onChange={event => onChoose(event.target.value)}
        className='min-h-11 w-full min-w-0 appearance-none truncate border border-muted bg-white pr-9 pl-3 text-base text-ink focus-ring'
      >
        {options.map(({ id, text }) => (
          <option key={id} value={id}>
            {text}
          </option>
        ))}
      </select>
      <span className='pointer-events-none absolute right-3 text-ink'>
        <Chevron direction='down' />
      </span>
    </span>
  </label>
)
