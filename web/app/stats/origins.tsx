import { useState } from 'react'
import { Button } from 'react-aria-components'
import type { OriginAnswer, OriginsAnswer } from '../api/answers.ts'
import { CHIP, QUIET_BUTTON, ROW } from '../components/classes.ts'
import { Empty, Note } from '../components/notices.tsx'
import { capitalized } from '../format/format.ts'
import { linesPath, panned, viewAround, zoomed } from './map.ts'
import type { Land, MapView } from './map.ts'
import { partProps } from './parts.tsx'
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

const OriginsMap = ({
  origins,
  home,
  land,
}: {
  origins: readonly OriginAnswer[]
  home: OriginsAnswer[`home`]
  land: Land
}) => {
  const [tapped, setTapped] = useState<OriginAnswer | null>(null)
  const [view, setView] = useState<MapView>(() =>
    viewAround([
      ...origins.map(({ place }) => place),
      ...(home === null ? [] : [home]),
    ]),
  )
  const dot = view.height / 45
  return (
    <>
      <svg
        viewBox={`${view.west} ${-view.north} ${view.width} ${view.height}`}
        className='aspect-[4/3] w-full border border-muted bg-white'
      >
        <title>Where the record was made</title>
        <path
          d={linesPath(land.land, view)}
          className='fill-fill stroke-muted'
          strokeWidth={view.height / 400}
        />
        <path
          d={linesPath(land.borders, view)}
          className='fill-none stroke-line'
          strokeWidth={view.height / 400}
        />
        {home === null ? null : (
          <rect
            x={home.longitude - dot}
            y={-home.latitude - dot}
            width={2 * dot}
            height={2 * dot}
            className='fill-white stroke-ink'
            strokeWidth={dot / 2}
          >
            <title>Home</title>
          </rect>
        )}
        {origins.map(origin => (
          <circle
            key={origin.company}
            cx={origin.place.longitude}
            cy={-origin.place.latitude}
            r={origin === tapped ? dot * 1.5 : dot}
            {...partProps(originLabel(origin), origin === tapped, () =>
              setTapped(origin),
            )}
            className={`cursor-pointer outline-none ${origin === tapped ? `fill-accent` : `fill-ink focus-visible:fill-accent`}`}
          />
        ))}
      </svg>
      <div className='grid grid-cols-3 gap-2'>
        <MapButton onPress={() => setView(zoomed(view, 0.6))}>
          Zoom in
        </MapButton>
        <MapButton onPress={() => setView(panned(view, 0, -0.25))}>
          Up
        </MapButton>
        <MapButton onPress={() => setView(zoomed(view, 1.6))}>
          Zoom out
        </MapButton>
        <MapButton onPress={() => setView(panned(view, -0.25, 0))}>
          Left
        </MapButton>
        <MapButton onPress={() => setView(panned(view, 0, 0.25))}>
          Down
        </MapButton>
        <MapButton onPress={() => setView(panned(view, 0.25, 0))}>
          Right
        </MapButton>
      </div>
      {tapped === null ? null : (
        <Note title={stagesText(tapped)}>
          <p className='text-muted'>{tapped.company}</p>
        </Note>
      )}
      <ul>
        {origins.map(origin => (
          <li key={origin.company}>
            <Button
              className={`${ROW} w-full text-left focus-ring`}
              onPress={() => setTapped(origin)}
            >
              <span className='flex-1'>{origin.company}</span>
              <span className='text-muted'>{stagesText(origin)}</span>
            </Button>
          </li>
        ))}
      </ul>
    </>
  )
}

const MapButton = ({
  onPress,
  children,
}: {
  onPress: () => void
  children: string
}) => (
  <Button className={`${QUIET_BUTTON} px-1`} onPress={onPress}>
    {children}
  </Button>
)

const stagesText = ({ stages }: OriginAnswer): string =>
  capitalized(stages.join(`, `))

const originLabel = (origin: OriginAnswer): string =>
  `${stagesText(origin)}: ${origin.company}`
