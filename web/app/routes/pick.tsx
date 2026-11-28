import { ToggleButton, ToggleButtonGroup } from 'react-aria-components'
import { useSearchParams } from 'react-router'
import type {
  CollectionAnswer,
  SuggestionAnswer,
  SuggestionsAnswer,
} from '../api/answers.ts'
import { fetchAnswer } from '../api/fetch-answer.ts'
import { tagCounts } from '../collection/filters.ts'
import { CHIP } from '../components/classes.ts'
import { Empty } from '../components/notices.tsx'
import { Page } from '../components/page.tsx'
import { ReleaseRow } from '../components/release-row.tsx'
import { clock, counted, dayOf, minutesText } from '../format/format.ts'
import { useSetParam } from '../routing.ts'
import type { Route } from './+types/pick.ts'

export const clientLoader = async ({ request }: Route.ClientLoaderArgs) => {
  const [answer, { releases }] = await Promise.all([
    fetchAnswer<SuggestionsAnswer>(
      `/api/suggestions${new URL(request.url).search}`,
    ),
    fetchAnswer<CollectionAnswer>(`/api/collection`),
  ])
  return { answer, tags: tagCounts(releases).map(([tag]) => tag) }
}

const Pick = ({ loaderData: { answer, tags } }: Route.ComponentProps) => {
  const [params, setParams] = useSearchParams()
  const choose = useSetParam()
  return (
    <Page title='Pick a record'>
      <ToggleButton
        className={`${CHIP} self-start`}
        isSelected={params.get(`this_hour`) === `true`}
        onChange={isSelected => choose(`this_hour`, isSelected ? `true` : null)}
      >
        Fits this hour
      </ToggleButton>
      <Choice
        label='Time available'
        options={TIMES}
        chosen={chosenTime(params)}
        onChoose={time =>
          setParams(previous => withTime(previous, time), { replace: true })
        }
      />
      <Choice
        label='Genre or style'
        options={tags.map(tag => ({ id: tag, text: tag }))}
        chosen={params.get(`tag`)}
        onChoose={tag => choose(`tag`, tag)}
      />
      <Suggestions answer={answer} />
    </Page>
  )
}
export default Pick

/** A name of the API's parameter and its minutes */
const TIMES = [
  { id: `side_minutes=15`, text: `A side in 15 min` },
  { id: `side_minutes=20`, text: `A side in 20 min` },
  { id: `side_minutes=25`, text: `A side in 25 min` },
  { id: `minutes=30`, text: `All of it in 30 min` },
  { id: `minutes=45`, text: `All of it in 45 min` },
  { id: `minutes=60`, text: `All of it in 60 min` },
]

const chosenTime = (params: URLSearchParams): string | null =>
  TIMES.find(({ id }) => {
    const [name = ``, minutes] = id.split(`=`)
    return params.get(name) === minutes
  })?.id ?? null

const withTime = (
  params: URLSearchParams,
  time: string | null,
): URLSearchParams => {
  const next = new URLSearchParams(params)
  for (const name of [`side_minutes`, `minutes`, `unknown`]) {
    next.delete(name)
  }
  if (time !== null) {
    const [name = ``, minutes = ``] = time.split(`=`)
    next.set(name, minutes)
  }
  return next
}

const Choice = ({
  label,
  options,
  chosen,
  onChoose,
}: {
  label: string
  options: readonly { id: string; text: string }[]
  chosen: string | null
  onChoose: (id: string | null) => void
}) => (
  <ToggleButtonGroup
    aria-label={label}
    selectionMode='single'
    selectedKeys={chosen === null ? [] : [chosen]}
    onSelectionChange={keys => onChoose([...keys].map(String)[0] ?? null)}
    className='-mx-5 flex gap-2 overflow-x-auto px-5 py-0.5'
  >
    {options.map(({ id, text }) => (
      <ToggleButton key={id} id={id} className={`${CHIP} shrink-0`}>
        {text}
      </ToggleButton>
    ))}
  </ToggleButtonGroup>
)

const Suggestions = ({ answer }: { answer: SuggestionsAnswer }) => {
  const [params] = useSearchParams()
  const isBySide = params.has(`side_minutes`)
  if (!answer.suggest) {
    return (
      <Empty title='Suggestions are off'>
        <p className='text-muted'>Turn on [suggest] in config.toml.</p>
      </Empty>
    )
  }
  if (answer.suggestions.length === 0) {
    return (
      <Empty title='Nothing fits'>
        <p className='text-muted'>Try another choice.</p>
        <UnknownToggle answer={answer} />
      </Empty>
    )
  }
  return (
    <>
      <ul>
        {answer.suggestions.map(suggestion => (
          <ReleaseRow key={suggestion.discogs_id} release={suggestion}>
            {durationText(suggestion, isBySide)}
            <br />
            {suggestion.last_played_at === null
              ? `No play`
              : dayOf(suggestion.last_played_at)}
          </ReleaseRow>
        ))}
      </ul>
      <UnknownToggle answer={answer} />
      <p className='text-muted'>
        Records unplayed the longest come first, then the ones most like the
        last record.
      </p>
    </>
  )
}

/** Whether records of unknown length count, shown where they would matter */
const UnknownToggle = ({ answer }: { answer: SuggestionsAnswer }) => {
  const [params] = useSearchParams()
  const setParam = useSetParam()
  const isOn = params.get(`unknown`) === `true`
  return answer.unknown === 0 && !isOn ? null : (
    <ToggleButton
      className={`${CHIP} self-center`}
      isSelected={isOn}
      onChange={isSelected => setParam(`unknown`, isSelected ? `true` : null)}
    >
      {isOn
        ? `Unknown lengths included`
        : `Include ${counted(answer.unknown, `record`)} of unknown length`}
    </ToggleButton>
  )
}

/** The longest side that fits, or the whole record's length */
const durationText = (
  { duration_ms: durationMs, fitting_side: side }: SuggestionAnswer,
  isBySide: boolean,
): string => {
  if (isBySide) {
    return side === null
      ? `Length unknown`
      : `Side ${side.side} ${clock(side.duration_ms)}`
  }
  return durationMs === null
    ? `Length unknown`
    : minutesText(durationMs / 60_000)
}
