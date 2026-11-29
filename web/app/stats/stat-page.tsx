import type { ReactNode } from 'react'
import { useNavigation } from 'react-router'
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
    <Page
      title={SCREENS[slot].name}
      hasHeading
      back={{ to: `/history/stats`, label: `All stats` }}
    >
      <div
        className={`flex flex-col gap-3.5 ${isLoading ? `opacity-50` : ``}`}
        aria-busy={isLoading}
      >
        {children}
      </div>
    </Page>
  )
}
