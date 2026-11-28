import type { TracesAnswer } from '../api/answers.ts'
import { fetchAnswer } from '../api/fetch-answer.ts'
import { StatPage } from '../stats/stat-page.tsx'
import { Traces } from '../stats/traces.tsx'
import type { Route } from './+types/trace-stat.ts'

export const clientLoader = () => fetchAnswer<TracesAnswer>(`/api/stats/traces`)

const TracesStat = ({ loaderData }: Route.ComponentProps) => (
  <StatPage slot='trace'>
    <Traces answer={loaderData} />
  </StatPage>
)
export default TracesStat
