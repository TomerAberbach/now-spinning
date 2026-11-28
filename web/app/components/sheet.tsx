import type { ReactNode } from 'react'
import {
  Button,
  Dialog,
  Heading,
  Modal,
  ModalOverlay,
} from 'react-aria-components'

/** A dialog that rises from the bottom, or beside the page on a wide screen,
 * closed by its button, Escape or a tap outside */
export const Sheet = ({
  title,
  children,
  isOpen,
  onOpenChange,
}: {
  title: string
  children: ReactNode
  isOpen: boolean
  onOpenChange: (isOpen: boolean) => void
}) => (
  <ModalOverlay
    isDismissable
    isOpen={isOpen}
    onOpenChange={onOpenChange}
    className='fixed inset-0 z-10 flex items-end justify-center bg-ink/45 pt-12 lg:items-stretch lg:justify-end lg:pt-0'
  >
    <Modal className='max-h-full w-full max-w-xl overflow-y-auto border-t-2 border-ink bg-white p-5 lg:max-w-md lg:border-t-0 lg:border-l-2'>
      <Dialog className='flex flex-col gap-3.5 outline-none'>
        <div className='flex items-center justify-between'>
          <Heading slot='title' className='font-display text-2xl'>
            {title}
          </Heading>
          <Button
            slot='close'
            aria-label='Close'
            className='flex size-11 items-center justify-center focus-ring'
          >
            <CloseIcon />
          </Button>
        </div>
        {children}
      </Dialog>
    </Modal>
  </ModalOverlay>
)

const CloseIcon = () => (
  <svg
    aria-hidden
    width='20'
    height='20'
    viewBox='0 0 24 24'
    fill='none'
    stroke='currentColor'
    strokeWidth='2'
  >
    <path d='M5 5l14 14M19 5L5 19' />
  </svg>
)
