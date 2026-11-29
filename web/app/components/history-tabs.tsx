import { NavLink } from 'react-router'
import { SEGMENT, SEGMENTS } from './classes.ts'

export const HistoryTabs = () => (
  <nav aria-label='History' className={SEGMENTS}>
    <NavLink to='/history' end className={SEGMENT}>
      Timeline
    </NavLink>
    <NavLink to='/history/stats' className={SEGMENT}>
      Stats
    </NavLink>
  </nav>
)
