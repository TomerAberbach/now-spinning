import { Link } from 'react-router'
import { ROW } from '../components/classes.ts'
import { HistoryTabs } from '../components/history-tabs.tsx'
import { Page } from '../components/page.tsx'
import { SLOTS } from '../panel/slots.ts'

const Stats = () => (
  <Page title='History'>
    <HistoryTabs />
    <ul>
      {SLOTS.map(({ slot, name }) => (
        <li key={slot}>
          <Link to={`/history/stats/${slot}`} className={ROW}>
            <span className='flex flex-1 flex-col'>
              <span className='font-semibold'>{name}</span>
              <span className='text-muted'>{ABOUT[slot]}</span>
            </span>
          </Link>
        </li>
      ))}
    </ul>
  </Page>
)
export default Stats

const ABOUT: Record<(typeof SLOTS)[number][`slot`], string> = {
  listening: `The days with a record on`,
  distance: `How much groove the needle traced`,
  trace: `The level of each track of a record`,
  clock: `The hours listened in`,
  decades: `When the music came out`,
  connections: `The names records share`,
  collection: `How much of the collection is played`,
  genres: `What was listened to week by week`,
  most_played: `The records played most`,
  origins: `Where records were made`,
}
