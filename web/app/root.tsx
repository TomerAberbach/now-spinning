import displayFont from '@fontsource/dm-serif-display/files/dm-serif-display-latin-400-normal.woff2?url'
import sansFont from '@fontsource/instrument-sans/files/instrument-sans-latin-400-normal.woff2?url'
import type { ReactNode } from 'react'
import { RouterProvider } from 'react-aria-components'
import {
  Links,
  Meta,
  Outlet,
  Scripts,
  ScrollRestoration,
  useHref,
  useNavigate,
} from 'react-router'
import type { Route } from './+types/root.ts'
import { isNotFound } from './api/fetch-answer.ts'
import stylesheet from './app.css?url'
import { QUIET_BUTTON } from './components/classes.ts'
import { Empty, Skeleton } from './components/notices.tsx'
import { Page } from './components/page.tsx'
import { LiveProvider } from './live/live-provider.tsx'
import NotFound from './routes/not-found.tsx'

export const links: Route.LinksFunction = () => [
  { rel: `stylesheet`, href: stylesheet },
  { rel: `icon`, href: `/icon.svg`, type: `image/svg+xml`, sizes: `any` },
  { rel: `manifest`, href: `/manifest.webmanifest` },
  ...[sansFont, displayFont].map(href => ({
    rel: `preload`,
    href,
    as: `font`,
    type: `font/woff2`,
    crossOrigin: `anonymous` as const,
  })),
]

export const Layout = ({ children }: { children: ReactNode }) => (
  <html lang='en'>
    <head>
      <meta charSet='utf-8' />
      <meta
        name='viewport'
        content='width=device-width, initial-scale=1, viewport-fit=cover'
      />
      <meta name='theme-color' content='#f8f8f8' />
      <Meta />
      <Links />
    </head>
    <body className='flex min-h-dvh flex-col'>
      {children}
      <ScrollRestoration />
      <Scripts />
    </body>
  </html>
)

const Providers = ({ children }: { children: ReactNode }) => {
  const navigate = useNavigate()
  return (
    // React Aria links navigate through the router
    <RouterProvider
      navigate={(href, options) => void navigate(href, options)}
      useHref={useHref}
    >
      <LiveProvider>{children}</LiveProvider>
    </RouterProvider>
  )
}

const App = () => (
  <Providers>
    <Outlet />
  </Providers>
)
export default App

export const HydrateFallback = () => (
  <main className='mx-auto w-full max-w-3xl px-5 pt-18'>
    <Skeleton heights={[`h-72`, `h-8 w-3/4`, `h-6 w-1/2`]} />
  </main>
)

export const ErrorBoundary = ({ error }: Route.ErrorBoundaryProps) => (
  <Providers>{isNotFound(error) ? <NotFound /> : <Failed />}</Providers>
)

const Failed = () => (
  <Page title='Now Spinning'>
    <Empty title='This page couldn’t be loaded'>
      <p className='text-muted'>
        Check that this device is on the home network. Listening and the panel
        aren’t affected.
      </p>
      <button
        type='button'
        className={QUIET_BUTTON}
        onClick={() => location.reload()}
      >
        Try again
      </button>
    </Empty>
  </Page>
)
