export const Select = ({
  label,
  className,
  options,
  chosen,
  onChoose,
}: {
  label: string
  className: string
  options: readonly { id: string; text: string }[]
  chosen: string
  onChoose: (id: string) => void
}) => (
  <select
    aria-label={label}
    value={chosen}
    onChange={event => onChoose(event.target.value)}
    className={`${className} max-w-full self-start bg-paper`}
  >
    {options.map(({ id, text }) => (
      <option key={id} value={id}>
        {text}
      </option>
    ))}
  </select>
)
