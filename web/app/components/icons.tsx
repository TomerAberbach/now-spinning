/** The outline of a record */
export const RECORD = `M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18M12 10a2 2 0 1 0 0 4a2 2 0 0 0 0-4`

export const Icon = ({ path, size = 22 }: { path: string; size?: number }) => (
  <svg
    aria-hidden
    width={size}
    height={size}
    viewBox='0 0 24 24'
    fill='none'
    stroke='currentColor'
    strokeWidth='2'
    className='shrink-0'
  >
    <path d={path} />
  </svg>
)

export const Chevron = ({
  direction,
}: {
  direction: `left` | `right` | `down`
}) => <Icon path={CHEVRONS[direction]} size={16} />

const CHEVRONS = {
  left: `M15 5l-7 7l7 7`,
  right: `M9 5l7 7l-7 7`,
  down: `M5 9l7 7l7-7`,
}
