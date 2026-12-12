import type { ReactNode } from 'react'
import { Link, NavLink, useLocation, useNavigation } from 'react-router'
import type { Connection } from '../live/connection.ts'
import { useConnection } from '../live/live-provider.tsx'
import { DiscogsCredit } from './discogs-credit.tsx'
import { Chevron, Icon, RECORD } from './icons.tsx'

/** A page's header, content and tabs */
export const Page = ({
  title,
  isWide = false,
  hasHeading = false,
  back,
  action,
  releaseId,
  children,
}: {
  title: string
  /** Whether a wide screen is used in full */
  isWide?: boolean
  /** Whether a wide screen, whose header has no title, shows it above the
   * content. A tab's own page has its tab for one */
  hasHeading?: boolean
  back?: { to: string; label: string }
  /** A button at the top of a narrow screen */
  action?: ReactNode
  /** The one release the page is about */
  releaseId?: number | undefined
  children: ReactNode
}) => {
  const isLoading = useNavigation().state === `loading`
  return (
    <>
      <title>{`${title} · Now Spinning`}</title>
      <header className={HEADER}>
        <div className='mx-auto grid h-14 w-full max-w-6xl grid-cols-[minmax(0,1fr)_auto] items-center gap-4 pr-3 pl-5 lg:h-16 lg:grid-cols-[1fr_auto_1fr] lg:pr-5'>
          <h1 className='truncate font-display text-2xl lg:hidden'>{title}</h1>
          <Link
            to='/'
            className='hidden items-center gap-2.5 justify-self-start font-display text-2xl text-ink no-underline focus-ring lg:flex'
          >
            <Icon path={RECORD} />
            Now Spinning
          </Link>
          <Tabs
            className='hidden h-16 gap-8 lg:flex'
            tabClassName='border-y-3 [&[data-shown]]:border-b-ink'
          />
          <div className='flex items-center justify-end gap-1 lg:gap-5'>
            {action}
            <ConnectionStatus />
            <NavLink
              to='/data'
              className='flex min-h-11 min-w-11 items-center justify-center gap-1.5 text-sm text-muted no-underline focus-ring aria-[current=page]:font-semibold aria-[current=page]:text-ink'
            >
              <Icon path='M5 6c0-4 14-4 14 0s-14 4-14 0v12c0 4 14 4 14 0V6M5 12c0 4 14 4 14 0' />
              <span className='sr-only lg:not-sr-only'>Data</span>
            </NavLink>
          </div>
        </div>
        {isLoading ? (
          <div
            aria-hidden
            className='absolute inset-x-0 -bottom-px appear-late'
          >
            <div className='h-0.5 animate-pulse bg-accent' />
          </div>
        ) : null}
      </header>
      <main
        className={`mx-auto flex w-full flex-1 flex-col gap-3.5 px-5 pt-4 pb-28 lg:pt-8 lg:pb-12 ${isWide ? `max-w-6xl` : `max-w-3xl`}`}
      >
        {back === undefined ? null : (
          <Link
            to={back.to}
            className='-mt-2 flex min-h-11 items-center gap-1.5 self-start text-muted no-underline focus-ring'
          >
            <Chevron direction='left' />
            {back.label}
          </Link>
        )}
        <h1
          className={
            hasHeading
              ? `hidden font-display text-4xl lg:block`
              : `sr-only max-lg:hidden`
          }
        >
          {title}
        </h1>
        {children}
        <DiscogsCredit releaseId={releaseId} />
      </main>
      <div className={FOOTER}>
        <Tabs
          className='mx-auto grid h-16 w-full max-w-3xl grid-cols-4'
          tabClassName='flex-col border-t-3 text-xs [&[data-shown]]:border-t-ink'
          hasIcons
        />
      </div>
    </>
  )
}

const HEADER = `sticky top-0 z-1 border-b border-line bg-paper`
const FOOTER = `fixed inset-x-0 bottom-0 border-t border-line bg-paper pb-[env(safe-area-inset-bottom)] lg:hidden`

/** The bars of a page whose path isn't known yet */
export const PageFallback = ({ children }: { children: ReactNode }) => (
  <>
    <header className={HEADER}>
      <div className='h-14 lg:h-16' />
    </header>
    <main className='mx-auto w-full max-w-3xl flex-1 px-5 pt-4 lg:pt-8'>
      {children}
    </main>
    <div className={FOOTER}>
      <div className='h-16' />
    </div>
  </>
)

const ConnectionStatus = () => {
  const { connection } = useConnection()
  return (
    <output
      className={`flex items-center gap-2 text-sm whitespace-nowrap text-muted ${connection.state === `connecting` ? `appear-late` : ``}`}
    >
      <span
        aria-hidden
        className={`size-2 rounded-full ${connection.state === `live` ? `bg-accent` : `border-2 border-muted`}`}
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
}) => {
  const { pathname } = useLocation()
  const navigation = useNavigation()
  // A tab is shown chosen when it is pressed, before its page has loaded
  const shown = navigation.location?.pathname ?? pathname
  return (
    <nav aria-label='Pages' className={className}>
      {TABS.map(({ to, label, path }) => (
        <NavLink
          key={to}
          to={to}
          end={to === `/`}
          prefetch='render'
          data-shown={isUnder(shown, to) ? `` : undefined}
          className={`${tabClassName} flex items-center justify-center gap-1 border-transparent text-muted no-underline focus-ring [&[data-shown]]:font-semibold [&[data-shown]]:text-ink`}
        >
          {hasIcons ? <Icon path={path} /> : null}
          {/* As wide regular as semibold, so choosing one moves none */}
          <span className='grid justify-items-center'>
            <span className='col-start-1 row-start-1'>{label}</span>
            <span
              aria-hidden
              className='invisible col-start-1 row-start-1 font-semibold'
            >
              {label}
            </span>
          </span>
        </NavLink>
      ))}
    </nav>
  )
}

const isUnder = (pathname: string, to: string): boolean =>
  pathname === to || (to !== `/` && pathname.startsWith(`${to}/`))

const TABS = [
  {
    to: `/`,
    label: `Now`,
    path: RECORD,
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
