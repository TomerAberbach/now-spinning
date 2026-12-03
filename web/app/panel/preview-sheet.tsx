import { useEffect, useState } from 'react'
import { Button } from 'react-aria-components'
import type { IdleSlot } from '../api/answers.ts'
import { postChange } from '../api/post-change.ts'
import type { ChangeResult } from '../api/post-change.ts'
import { BUTTON, QUIET_BUTTON } from '../components/classes.ts'
import { Note, Spinner } from '../components/notices.tsx'
import { Sheet } from '../components/sheet.tsx'
import { PanelBezel } from './panel-bezel.tsx'
import { SCREENS } from './slots.ts'

type Preview =
  | { state: `loading` }
  | { state: `drawn`; src: string; isSparse: boolean }
  | { state: `missing`; title: string; canShow: boolean }

export const PreviewSheet = ({
  slot,
  queued,
  whyNotNow,
  isLive,
  onClose,
  onChanged,
}: {
  slot: IdleSlot
  queued: IdleSlot | null
  /** Why no screen can be shown now, or null where one can */
  whyNotNow: string | null
  isLive: boolean
  onClose: () => void
  onChanged: (result: ChangeResult) => void
}) => {
  const preview = usePreview(slot)
  const [isSending, setIsSending] = useState(false)
  const isPending = isSending || preview.state === `loading`
  const canSend = isLive && (preview.state !== `missing` || preview.canShow)
  const send = async (change: `show` | `queue`) => {
    setIsSending(true)
    onChanged(await postChange(`/api/panel/${change}/${slot}`))
  }
  return (
    <Sheet title={SCREENS[slot].name} onClose={onClose}>
      <PreviewPicture preview={preview} name={SCREENS[slot].name} />
      {whyNotNow === null ? null : <p>{whyNotNow}</p>}
      <div className='grid grid-cols-2 gap-3'>
        <Button
          className={BUTTON}
          isDisabled={!canSend || whyNotNow !== null}
          isPending={isPending}
          onPress={() => void send(`show`)}
        >
          Show now
        </Button>
        <Button
          className={QUIET_BUTTON}
          isDisabled={!canSend}
          isPending={isPending}
          onPress={() => void send(`queue`)}
        >
          Show next
        </Button>
      </div>
      <p className='text-muted'>
        {queued === null || queued === slot
          ? `Showing it flashes the panel. The rotation goes on from it.`
          : `Show next replaces ${SCREENS[queued].name}.`}
      </p>
    </Sheet>
  )
}

const usePreview = (slot: IdleSlot): Preview => {
  const [preview, setPreview] = useState<Preview>({ state: `loading` })
  useEffect(() => {
    const aborting = new AbortController()
    let url: string | undefined
    const load = async () => {
      try {
        const response = await fetch(`/api/panel/previews/${slot}`, {
          signal: aborting.signal,
        })
        if (!response.ok) {
          setPreview(MISSING[response.status] ?? FAILED)
          return
        }
        const isSparse = response.headers.get(`X-Sparse`) === `true`
        url = URL.createObjectURL(await response.blob())
        setPreview({ state: `drawn`, src: url, isSparse })
      } catch {
        if (!aborting.signal.aborted) {
          setPreview(FAILED)
        }
      }
    }
    void load()
    return () => {
      aborting.abort()
      if (url !== undefined) {
        URL.revokeObjectURL(url)
      }
    }
  }, [slot])
  return preview
}

const FAILED: Preview = {
  state: `missing`,
  title: `The preview couldn’t be drawn`,
  canShow: true,
}

const MISSING: Partial<Record<number, Preview>> = {
  404: { state: `missing`, title: `Nothing to show yet`, canShow: false },
  501: {
    state: `missing`,
    title: `Previews need the eink extra`,
    canShow: true,
  },
}

const PreviewPicture = ({
  preview,
  name,
}: {
  preview: Preview
  name: string
}) => {
  switch (preview.state) {
    case `loading`:
      return (
        <PanelBezel>
          <output aria-label='Loading' className='appear-late'>
            <Spinner />
          </output>
        </PanelBezel>
      )
    case `missing`:
      return <Note title={preview.title} />
    case `drawn`:
      return (
        <>
          <PanelBezel>
            <img
              src={preview.src}
              alt={`${name} as the panel would show it now`}
              decoding='sync'
              className='size-full'
            />
          </PanelBezel>
          {preview.isSparse ? (
            <Note title='The rotation skips this one'>
              <p>It has too little to show so far. You can still show it.</p>
            </Note>
          ) : null}
        </>
      )
  }
}
