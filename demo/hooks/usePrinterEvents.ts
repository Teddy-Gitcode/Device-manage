'use client'
import { useEffect, useReducer } from 'react'

export type EventLevel = 'critical' | 'warning' | 'info' | 'ok'

export interface PrinterEvent {
  id:         string
  deviceId:   string
  deviceName: string
  type:       'jam' | 'cover_open' | 'toner_low' | 'paper_empty' |
              'job_complete' | 'job_held' | 'offline' | 'online' | 'info'
  level:      EventLevel
  message:    string
  timestamp:  string
}

interface State {
  events:    PrinterEvent[]
  connected: boolean
}

type Action =
  | { type: 'EVENT';        payload: PrinterEvent }
  | { type: 'CONNECTED' }
  | { type: 'DISCONNECTED' }

function reducer(state: State, action: Action): State {
  switch (action.type) {
    case 'EVENT':
      return { ...state, events: [action.payload, ...state.events].slice(0, 100) }
    case 'CONNECTED':
      return { ...state, connected: true }
    case 'DISCONNECTED':
      return { ...state, connected: false }
  }
}

/* ── Demo: a simulated event stream ───────────────────────────────────────────
 * The real app gets these over a WebSocket from the SNMP poller. The demo has
 * no poller, so this plays the same kind of events against the demo fleet:
 * mostly finished jobs, with a jam, an open cover, low toner or a printer
 * dropping off the network every so often — and each fault clears again. */

interface FleetPrinter {
  id: string; name: string; model: string; location: string
  health: number; alerts: string[]; toners: { name: string; level: number }[]
}

const PEOPLE = ['Jane Doe', 'John Smith', 'Mary Wanjiru', 'Peter Otieno', 'Grace Achieng', 'David Kiprop', 'Lucy Njeri', 'Faith Chebet']
const DOCS   = ['Invoice batch 4471.pdf', 'Payroll summary.xlsx', 'Delivery note DN-2290.pdf', 'Board pack Q4.pptx', 'Purchase order PO-8812.pdf', 'Shipping labels 3305.pdf', 'Contract draft v3.docx']
const pick   = <T,>(xs: T[]) => xs[Math.floor(Math.random() * xs.length)]
let seq = 0

function event(p: FleetPrinter, type: PrinterEvent['type'], level: EventLevel, message: string, agoMs = 0): PrinterEvent {
  return { id: `demo-${++seq}`, deviceId: p.id, deviceName: p.name, type, level, message, timestamp: new Date(Date.now() - agoMs).toISOString() }
}

/** What the fleet looks like when the page opens: today's open faults. */
function opening(fleet: FleetPrinter[]): PrinterEvent[] {
  const out: PrinterEvent[] = []
  fleet.forEach((p, i) => {
    const ago = (i + 2) * 97_000
    if (p.health === 5) out.push(event(p, 'offline', 'critical', `${p.name} stopped responding`, ago))
    for (const a of p.alerts) {
      const l = a.toLowerCase()
      if (l.includes('jam')) out.push(event(p, 'jam', 'critical', a, ago))
      else if (l.includes('cover')) out.push(event(p, 'cover_open', 'warning', a, ago))
      else if (l.includes('toner')) out.push(event(p, 'toner_low', 'warning', a, ago))
      else if (l.includes('tray') && l.includes('empty')) out.push(event(p, 'paper_empty', 'warning', a, ago))
    }
  })
  return out.sort((a, b) => b.timestamp.localeCompare(a.timestamp))
}

/** The next thing to happen somewhere in the fleet. */
function next(fleet: FleetPrinter[], faults: Map<string, PrinterEvent['type']>): PrinterEvent {
  const online = fleet.filter(p => p.health !== 5)
  const r = Math.random()

  // A fault that has been showing a while gets cleared.
  if (faults.size > 0 && r < 0.22) {
    const [id, type] = pick(Array.from(faults.entries()))
    faults.delete(id)
    const p = fleet.find(x => x.id === id)!
    const fixed = { jam: 'Jam cleared, printing resumed', cover_open: 'Cover closed, ready', paper_empty: 'Paper loaded, ready', offline: 'Back online', toner_low: 'Toner replaced' }
    return event(p, 'online', 'ok', fixed[type as keyof typeof fixed] ?? 'Ready')
  }

  const p = pick(online)
  if (r < 0.32) { faults.set(p.id, 'jam');         return event(p, 'jam', 'critical', pick(['Paper jam in tray 2', 'Paper jam in the fuser area', 'Paper misfeed from tray 1'])) }
  if (r < 0.42) { faults.set(p.id, 'cover_open');  return event(p, 'cover_open', 'warning', pick(['Front cover open', 'Right side cover open', 'Toner door open'])) }
  if (r < 0.52) {
    const t = p.toners.length ? pick(p.toners) : { name: 'Toner', level: 12 }
    return event(p, 'toner_low', 'warning', `${t.name} low (${Math.max(3, Math.min(t.level, 18) - Math.floor(Math.random() * 5))}% left)`)
  }
  if (r < 0.57) { faults.set(p.id, 'paper_empty'); return event(p, 'paper_empty', 'warning', pick(['Tray 1 empty', 'Tray 2 empty', 'Load paper in tray 1'])) }
  if (r < 0.60) { faults.set(p.id, 'offline');     return event(p, 'offline', 'critical', `${p.name} stopped responding`) }
  const pages = pick([1, 2, 3, 4, 6, 12, 24])
  return event(p, 'job_complete', 'info', `${pick(PEOPLE)} printed ${pick(DOCS)} (${pages} page${pages > 1 ? 's' : ''})`)
}

export function usePrinterEvents() {
  const [state, dispatch] = useReducer(reducer, { events: [], connected: false })

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>
    let stopped = false
    const faults = new Map<string, PrinterEvent['type']>()

    fetch('/api/demo/fleet')
      .then(r => r.json() as Promise<FleetPrinter[]>)
      .then(fleet => {
        if (stopped || fleet.length === 0) return
        for (const e of opening(fleet).reverse()) dispatch({ type: 'EVENT', payload: e })
        dispatch({ type: 'CONNECTED' })
        const tick = (first = false) => {
          timer = setTimeout(() => {
            dispatch({ type: 'EVENT', payload: next(fleet, faults) })
            tick()
          }, first ? 4_000 : 8_000 + Math.random() * 7_000)
        }
        tick(true)
      })
      .catch(() => dispatch({ type: 'DISCONNECTED' }))

    return () => { stopped = true; clearTimeout(timer) }
  }, [])

  return state
}
