import { Link } from 'react-router'
import { ROW } from '../components/classes.ts'
import { HistoryTabs } from '../components/history-tabs.tsx'
import { Page } from '../components/page.tsx'
import { SCREENS, SLOTS } from '../panel/slots.ts'

const Stats = () => (
  <Page title='History'>
    <HistoryTabs />
    <ul>
      {SLOTS.map(slot => (
        <li key={slot}>
          <Link to={`/history/stats/${slot}`} className={ROW}>
            <span className='flex flex-1 flex-col'>
              <span className='font-semibold'>{SCREENS[slot].name}</span>
              <span className='text-muted'>{SCREENS[slot].about}</span>
            </span>
          </Link>
        </li>
      ))}
    </ul>
  </Page>
)
export default Stats
