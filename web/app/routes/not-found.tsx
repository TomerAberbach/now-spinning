import { Link } from 'react-router'
import { QUIET_BUTTON } from '../components/classes.ts'
import { Empty } from '../components/notices.tsx'
import { Page } from '../components/page.tsx'

const NotFound = () => (
  <Page title='Not found'>
    <Empty title='No such page'>
      <Link to='/' className={QUIET_BUTTON}>
        Go to Now
      </Link>
    </Empty>
  </Page>
)
export default NotFound
