import type { ReactNode } from 'react'

/** The panel's bezel, as large with a picture as without */
export const PanelBezel = ({ children }: { children: ReactNode }) => (
  <div className='border-8 border-frame bg-white'>
    <div className='flex aspect-[960/680] items-center justify-center text-muted'>
      {children}
    </div>
  </div>
)
