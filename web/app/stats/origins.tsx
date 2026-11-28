import { useState } from 'react'
import type { OriginsAnswer } from '../api/answers.ts'
import { CHIP } from '../components/classes.ts'
import { Empty } from '../components/notices.tsx'
import type { Land } from './map.ts'
import { OriginsMap } from './origins-map.tsx'
import { Select } from './select.tsx'

export const Origins = ({
  answer: { home, releases },
  land,
}: {
  answer: OriginsAnswer
  land: Land
}) => {
  const [chosen, setChosen] = useState(0)
  const release = releases[chosen]
  return release === undefined ? (
    <Empty title='No place known yet'>
      <p className='text-muted'>
        Companies are looked up as records play. Data has a button that looks
        them all up.
      </p>
    </Empty>
  ) : (
    <>
      <Select
        label='Record'
        className={CHIP}
        options={releases.map(({ title }, at) => ({
          id: String(at),
          text: title,
        }))}
        chosen={String(chosen)}
        onChoose={id => setChosen(Number(id))}
      />
      <OriginsMap
        key={release.discogs_id}
        origins={release.origins}
        home={home}
        land={land}
      />
      <p className='text-muted'>Map data from Natural Earth.</p>
    </>
  )
}
