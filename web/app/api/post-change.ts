import type { Refusal } from './answers.ts'

export type ChangeResult =
  | { state: `done` }
  | { state: `refused`; detail: string }
  /** The change may still be made */
  | { state: `unanswered` }

export const postChange = async (path: string): Promise<ChangeResult> => {
  try {
    const response = await fetch(path, { method: `POST` })
    if (response.ok) {
      return { state: `done` }
    }
    if (response.status === 503) {
      return { state: `unanswered` }
    }
    const { detail } = (await response.json()) as Refusal
    return { state: `refused`, detail }
  } catch {
    return { state: `unanswered` }
  }
}
