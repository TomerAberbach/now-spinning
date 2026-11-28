import type { ReactNode } from 'react'
import { Link, NavLink } from 'react-router'
import type { Connection } from '../live/connection.ts'
import { useConnection } from '../live/live-provider.tsx'

/** A page's header, content and tabs */
export const Page = ({
  title,
  isWide = false,
  children,
}: {
  title: string
  /** Whether a wide screen is used in full */
  isWide?: boolean
  children: ReactNode
}) => (
  <>
    <title>{`${title} | Now Spinning`}</title>
    <header className='sticky top-0 z-1 border-b border-line bg-paper'>
      <div className='mx-auto flex h-14 w-full max-w-6xl items-center gap-2.5 pr-3 pl-5'>
        <h1 className='flex-1 truncate font-display text-2xl'>{title}</h1>
        <Tabs className='hidden gap-6 lg:flex' tabClassName='h-14' />
        <ConnectionStatus />
        <Link
          to='/data'
          aria-label='Data'
          className='flex size-11 items-center justify-center text-ink'
        >
          <Icon path='M20 11a8 8 0 1 0-2.3 6.3M20 5v6h-6' />
        </Link>
      </div>
    </header>
    <main
      className={`mx-auto flex w-full flex-1 flex-col gap-3.5 px-5 pt-4 pb-28 lg:pt-8 lg:pb-8 ${isWide ? `max-w-6xl` : `max-w-3xl`}`}
    >
      {children}
    </main>
    <div className='fixed inset-x-0 bottom-0 border-t border-line bg-paper pb-[env(safe-area-inset-bottom)] lg:hidden'>
      <Tabs
        className='mx-auto grid h-16 w-full max-w-3xl grid-cols-4'
        tabClassName='flex-col text-xs'
        hasIcons
      />
    </div>
  </>
)

const ConnectionStatus = () => {
  const { connection } = useConnection()
  return (
    <output className='flex items-center gap-1.5 font-mono text-xs'>
      <span
        aria-hidden
        className={`size-2.5 rounded-full ${connection.state === `live` ? `bg-accent` : `border-2 border-muted`}`}
      />
      {STATUS[connection.state]}
    </output>
  )
}

const STATUS: Record<Connection[`state`], string> = {
  connecting: `Connecting`,
  live: `Live`,
  stopped: `Not running`,
  reconnecting: `Reconnecting`,
  offline: `Offline`,
}

const Tabs = ({
  className,
  tabClassName,
  hasIcons = false,
}: {
  className: string
  tabClassName: string
  hasIcons?: boolean
}) => (
  <nav aria-label='Pages' className={className}>
    {TABS.map(({ to, label, path }) => (
      <NavLink
        key={to}
        to={to}
        end={to === `/`}
        className={`${tabClassName} flex items-center justify-center gap-1 border-t-3 border-transparent text-muted no-underline aria-[current=page]:border-ink aria-[current=page]:font-semibold aria-[current=page]:text-ink`}
      >
        {hasIcons ? <Icon path={path} /> : null}
        {label}
      </NavLink>
    ))}
  </nav>
)

const TABS = [
  {
    to: `/`,
    label: `Now`,
    path: `M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18M12 10a2 2 0 1 0 0 4a2 2 0 0 0 0-4`,
  },
  { to: `/panel`, label: `Panel`, path: `M3 5h18v14H3zM7 9h10M7 13h6` },
  {
    to: `/history`,
    label: `History`,
    path: `M12 4a8 8 0 1 0 0 16a8 8 0 0 0 0-16M12 8v4l3 2`,
  },
  {
    to: `/collection`,
    label: `Collection`,
    path: `M4 4v16M8 4v16M12 4v16M16 5l4 15`,
  },
] as const

const Icon = ({ path }: { path: string }) => (
  <svg
    aria-hidden
    width='22'
    height='22'
    viewBox='0 0 24 24'
    fill='none'
    stroke='currentColor'
    strokeWidth='2'
  >
    <path d={path} />
  </svg>
)
