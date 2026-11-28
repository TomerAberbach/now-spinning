import { ToggleButton, ToggleButtonGroup } from 'react-aria-components'
import { useSearchParams } from 'react-router'
import type { CollectionAnswer, SuggestionsAnswer } from '../api/answers.ts'
import { fetchAnswer } from '../api/fetch-answer.ts'
import { tagCounts } from '../collection/filters.ts'
import { CHIP } from '../components/classes.ts'
import { Empty } from '../components/notices.tsx'
import { Page } from '../components/page.tsx'
import { ReleaseRow } from '../components/release-row.tsx'
import { dayOf, minutesText } from '../format/format.ts'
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
  const [params] = useSearchParams()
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
        options={MINUTES}
        chosen={params.get(`minutes`)}
        onChoose={minutes => choose(`minutes`, minutes)}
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

const MINUTES = [`30`, `45`, `60`].map(id => ({ id, text: `${id} min` }))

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
        <p className='text-muted'>
          A record with an unknown length fits no time. Try another choice.
        </p>
      </Empty>
    )
  }
  return (
    <>
      <ul>
        {answer.suggestions.map(suggestion => (
          <ReleaseRow key={suggestion.discogs_id} release={suggestion}>
            {suggestion.duration_ms === null
              ? `Length unknown`
              : minutesText(suggestion.duration_ms / 60_000)}
            <br />
            {suggestion.last_played_at === null
              ? `No play`
              : dayOf(suggestion.last_played_at)}
          </ReleaseRow>
        ))}
      </ul>
      <p className='text-muted'>
        Records unplayed the longest come first, then the ones most like the
        last record.
      </p>
    </>
  )
}
