import { createContext, useEffect, useRef } from 'react'
import type { ReactNode } from 'react'

export const EmbeddedDetails = createContext(false)
export interface TaskPanel {
  id: string
  completed: boolean
  trigger: HTMLElement | null
  nextAction: ReactNode
  onClose: () => void
  onResolved: () => void
  onBusy: (busy: boolean) => void
}
export function useTaskPanel(task: TaskPanel | undefined, open: (id: string, trigger?: HTMLElement) => void | Promise<void>, busy: boolean) {
  const callback = useRef(open)
  useEffect(() => { callback.current = open })
  useEffect(() => {
    if (!task?.id) return
    let active = true
    queueMicrotask(() => { if (active) void callback.current(task.id, task.trigger ?? undefined) })
    return () => { active = false }
  }, [task?.id, task?.trigger])
  const onBusy = task?.onBusy
  useEffect(() => {
    let active = true
    queueMicrotask(() => { if (active) onBusy?.(busy) })
    return () => { active = false }
  }, [busy, onBusy])
}
