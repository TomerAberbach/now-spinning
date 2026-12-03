import type { ReactNode } from 'react'

export const Note = ({
  title,
  children,
}: {
  title?: string
  children?: ReactNode
}) => (
  <div className='flex flex-col gap-1.5 border border-line bg-white px-4 py-3.5'>
    {title === undefined ? null : <p className='font-semibold'>{title}</p>}
    {children}
  </div>
)

export const Warning = ({
  title,
  children,
}: {
  title: string
  children?: ReactNode
}) => (
  <div
    role='alert'
    className='flex flex-col gap-1.5 border-2 border-accent bg-white px-3.5 py-3'
  >
    <p className='font-semibold'>{title}</p>
    {children}
  </div>
)

export const Empty = ({
  title,
  children,
}: {
  title: string
  children?: ReactNode
}) => (
  <div className='flex flex-1 flex-col items-center justify-center gap-3 px-6 py-16 text-center'>
    <h2 className='font-display text-2xl'>{title}</h2>
    {children}
  </div>
)

/** Blocks the shape of what is loading */
export const Skeleton = ({ heights }: { heights: readonly string[] }) => (
  <output aria-label='Loading' className='flex appear-late flex-col gap-3.5'>
    {heights.map((height, at) => (
      <div key={at} className={`bg-fill ${height}`} />
    ))}
  </output>
)

export const Spinner = () => (
  <span
    aria-hidden
    className='size-4.5 shrink-0 animate-spin rounded-full border-3 border-line border-t-ink motion-reduce:animate-none'
  />
)

export const Label = ({ children }: { children: ReactNode }) => (
  <p className='font-mono text-xs uppercase'>{children}</p>
)
