import { Link } from 'react-router'
import { ROW } from '../components/classes.ts'
import { HistoryTabs } from '../components/history-tabs.tsx'
import { Chevron } from '../components/icons.tsx'
import { Page } from '../components/page.tsx'
import { SCREENS, SLOTS } from '../panel/slots.ts'

const Stats = () => (
  <Page title='History' isWide>
    <HistoryTabs />
    <ul className='lg:grid lg:grid-cols-2 lg:gap-x-12'>
      {SLOTS.map(slot => (
        <li key={slot}>
          <Link to={`/history/stats/${slot}`} className={`${ROW} focus-ring`}>
            <span className='flex flex-1 flex-col'>
              <span className='font-semibold'>{SCREENS[slot].name}</span>
              <span className='text-muted'>{SCREENS[slot].about}</span>
            </span>
            <Chevron direction='right' />
          </Link>
        </li>
      ))}
    </ul>
  </Page>
)
export default Stats
