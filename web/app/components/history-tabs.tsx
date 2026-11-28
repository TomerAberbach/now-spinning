import { NavLink } from 'react-router'
import { CHIP } from './classes.ts'

export const HistoryTabs = () => (
  <nav aria-label='History' className='flex gap-2'>
    <NavLink to='/history' end className={CHIP}>
      Timeline
    </NavLink>
    <NavLink to='/history/stats' className={CHIP}>
      Stats
    </NavLink>
  </nav>
)
