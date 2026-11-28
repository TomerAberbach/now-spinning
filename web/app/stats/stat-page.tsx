import type { ReactNode } from 'react'
import { Link, useNavigation } from 'react-router'
import type { IdleSlot } from '../api/answers.ts'
import { Page } from '../components/page.tsx'
import { SCREENS } from '../panel/slots.ts'

/** A screen's chart on a page of its own */
export const StatPage = ({
  slot,
  children,
}: {
  slot: IdleSlot
  children: ReactNode
}) => {
  const isLoading = useNavigation().state === `loading`
  return (
    <Page title={SCREENS[slot].name}>
      <Link
        to='/history/stats'
        className='flex min-h-11 items-center self-start text-ink'
      >
        All stats
      </Link>
      <div
        className={`flex flex-col gap-3.5 ${isLoading ? `opacity-50` : ``}`}
        aria-busy={isLoading}
      >
        {children}
      </div>
    </Page>
  )
}
