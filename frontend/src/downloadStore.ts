import { useSyncExternalStore } from 'react'
import { api } from './api'
import type { PullEvent } from './types'

// A module-level download manager so pulls survive page navigation (the Models
// page can unmount and remount without stopping or losing a download).

type DL = { percent: number; status: string }

export interface DownloadsState {
  active: Record<string, DL>   // currently downloading
  paused: Record<string, DL>   // paused, resumable
  lastResult: { name: string; kind: 'success' | 'error'; text: string } | null
  completedCount: number       // bumps only on a successful finish
}

let state: DownloadsState = { active: {}, paused: {}, lastResult: null, completedCount: 0 }
const controllers: Record<string, AbortController> = {}
const listeners = new Set<() => void>()

function set(next: Partial<DownloadsState>) {
  state = { ...state, ...next }
  listeners.forEach((l) => l())
}

export const downloads = {
  subscribe(l: () => void) { listeners.add(l); return () => { listeners.delete(l) } },
  getSnapshot() { return state },
  activeCount() { return Object.keys(state.active).length },

  async start(name: string) {
    if (controllers[name]) return // already downloading
    const controller = new AbortController()
    controllers[name] = controller
    let last: DL = { percent: state.paused[name]?.percent ?? -1, status: 'starting…' }
    const paused = { ...state.paused }; delete paused[name]
    set({ active: { ...state.active, [name]: last }, paused, lastResult: null })

    // Ollama streams progress per layer (digest). Track each layer's bytes and
    // show OVERALL percent across all layers, so the bar doesn't jump backwards
    // when one layer finishes and the next begins.
    const layers: Record<string, { completed: number; total: number }> = {}

    let errored = false
    try {
      await api.streamPull(name, (ev: PullEvent) => {
        if (ev.type === 'progress') {
          if (ev.digest && ev.total) {
            layers[ev.digest] = { completed: ev.completed ?? 0, total: ev.total }
          }
          let done = 0, total = 0
          for (const d in layers) { done += layers[d].completed; total += layers[d].total }
          const percent = total > 0 ? Math.round((done / total) * 100) : last.percent
          last = { percent, status: ev.status ?? last.status }
          set({ active: { ...state.active, [name]: last } })
        } else if (ev.type === 'error') {
          errored = true
          set({ lastResult: { name, kind: 'error', text: ev.text ?? 'Download failed.' } })
        }
      }, controller.signal)
    } catch (e) {
      if (controller.signal.aborted) {
        delete controllers[name]
        const active = { ...state.active }; delete active[name]
        if (controller.signal.reason === 'paused') {
          set({ active, paused: { ...state.paused, [name]: last } })
        } else {
          set({ active }) // cancelled
        }
        return
      }
      errored = true
      set({ lastResult: { name, kind: 'error', text: (e as Error).message } })
    }

    delete controllers[name]
    const active = { ...state.active }; delete active[name]
    if (!errored) {
      set({ active, lastResult: { name, kind: 'success', text: `Downloaded ${name}.` }, completedCount: state.completedCount + 1 })
    } else {
      set({ active })
    }
  },

  pause(name: string) { controllers[name]?.abort('paused') },

  cancel(name: string) {
    const c = controllers[name]
    if (c) { c.abort('cancelled') }
    else { const paused = { ...state.paused }; delete paused[name]; set({ paused }) }
  },

  clearResult() { if (state.lastResult) set({ lastResult: null }) },
}

export function useDownloads(): DownloadsState {
  return useSyncExternalStore(downloads.subscribe, downloads.getSnapshot)
}
