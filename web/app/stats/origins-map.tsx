import { useState } from 'react'
import { Button } from 'react-aria-components'
import type { OriginAnswer, OriginsAnswer } from '../api/answers.ts'
import { ROW } from '../components/classes.ts'
import { Icon } from '../components/icons.tsx'
import { Note } from '../components/notices.tsx'
import { capitalized } from '../format/format.ts'
import { linesPath, panned, viewAround, zoomed } from './map.ts'
import type { Land, MapView } from './map.ts'
import { partProps } from './parts.tsx'

export const OriginsMap = ({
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
        onPointerMove={event => {
          if (event.buttons === 1 && event.pointerType === `mouse`) {
            const { width, height } =
              event.currentTarget.getBoundingClientRect()
            setView(
              panned(view, -event.movementX / width, -event.movementY / height),
            )
          }
        }}
        className='aspect-[4/3] w-full border border-line bg-white'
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
      <div className='flex flex-wrap gap-1'>
        {MOVES.map(({ label, path, move }) => (
          <Button
            key={label}
            aria-label={label}
            className='flex size-11 items-center justify-center border border-muted bg-white focus-ring'
            onPress={() => setView(move(view))}
          >
            <Icon path={path} size={18} />
          </Button>
        ))}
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
      <p className='text-muted'>
        Map data from Natural Earth. Places ©{` `}
        <a
          href='https://www.openstreetmap.org/copyright'
          className='underline focus-ring'
        >
          OpenStreetMap contributors
        </a>
        .
      </p>
    </>
  )
}

const MOVES: readonly {
  label: string
  path: string
  move: (view: MapView) => MapView
}[] = [
  {
    label: `Zoom in`,
    path: `M12 5v14M5 12h14`,
    move: view => zoomed(view, 0.6),
  },
  {
    label: `Up`,
    path: `M5 15l7-7l7 7`,
    move: view => panned(view, 0, -0.25),
  },
  {
    label: `Zoom out`,
    path: `M5 12h14`,
    move: view => zoomed(view, 1.6),
  },
  {
    label: `Left`,
    path: `M15 5l-7 7l7 7`,
    move: view => panned(view, -0.25, 0),
  },
  {
    label: `Down`,
    path: `M5 9l7 7l7-7`,
    move: view => panned(view, 0, 0.25),
  },
  {
    label: `Right`,
    path: `M9 5l7 7l-7 7`,
    move: view => panned(view, 0.25, 0),
  },
]

const stagesText = ({ stages }: OriginAnswer): string =>
  capitalized(stages.join(`, `))

const originLabel = (origin: OriginAnswer): string =>
  `${stagesText(origin)}: ${origin.company}`
