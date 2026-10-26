'use client'
import { useEffect, useRef, useState } from 'react'
import Link from 'next/link'
import { AnimatePresence, motion } from 'framer-motion'
import { usePrinterEventsCtx } from '@/components/providers/WebSocketProvider'
import { IconAlert, IconAlertCircle, IconCheckCircle, IconX } from '@/components/ui/Icons'
import type { PrinterEvent } from '@/hooks/usePrinterEvents'

/* Pop-up notifications for faults as they happen: a jam, an open cover, low
 * toner, a printer dropping off the network, and the all-clear after. The
 * bell keeps the history; these only announce what just changed. */

const LOOK = {
  critical: { Icon: IconAlertCircle, fg: 'var(--status-danger-fg)',  bg: 'var(--status-danger-bg)',  label: 'Critical' },
  warning:  { Icon: IconAlert,       fg: 'var(--status-warning-fg)', bg: 'var(--status-warning-bg)', label: 'Warning' },
  ok:       { Icon: IconCheckCircle, fg: 'var(--status-success-fg)', bg: 'var(--status-success-bg)', label: 'Resolved' },
} as const

const SHOW_MS = 6500

export function LiveToasts() {
  const { events } = usePrinterEventsCtx()
  const [toasts, setToasts] = useState<PrinterEvent[]>([])
  const seen = useRef<Set<string> | null>(null)

  useEffect(() => {
    // Whatever was already open when the page loaded is in the bell, not here.
    if (seen.current === null) {
      if (events.length === 0) return
      seen.current = new Set(events.map(e => e.id))
      return
    }
    const fresh = events.filter(e => !seen.current!.has(e.id))
    fresh.forEach(e => seen.current!.add(e.id))
    const shown = fresh.filter(e => e.level in LOOK)
    if (shown.length === 0) return
    setToasts(t => [...shown, ...t].slice(0, 3))
    for (const e of shown) setTimeout(() => setToasts(t => t.filter(x => x.id !== e.id)), SHOW_MS)
  }, [events])

  return (
    <div style={{ position: 'fixed', top: 60, right: 16, zIndex: 1200, display: 'flex', flexDirection: 'column', gap: 8, width: 340, maxWidth: 'calc(100vw - 32px)', pointerEvents: 'none' }}>
      <AnimatePresence initial={false}>
        {toasts.map(e => {
          const look = LOOK[e.level as keyof typeof LOOK]
          return (
            <motion.div
              key={e.id}
              layout
              initial={{ opacity: 0, x: 40 }}
              animate={{ opacity: 1, x: 0 }}
              exit={{ opacity: 0, x: 40 }}
              transition={{ duration: 0.22 }}
              style={{
                pointerEvents: 'auto', display: 'flex', gap: 10, padding: '12px 12px 12px 14px',
                background: 'var(--neutral-bg-1)', borderRadius: 'var(--radius-card)', boxShadow: 'var(--shadow-16)',
                borderLeft: `4px solid ${look.fg}`,
              }}
            >
              <span style={{ width: 28, height: 28, borderRadius: 999, background: look.bg, color: look.fg, display: 'grid', placeItems: 'center', flexShrink: 0 }}>
                <look.Icon size={15} />
              </span>
              <Link href={`/devices/${e.deviceId}`} style={{ flex: 1, minWidth: 0, textDecoration: 'none', color: 'inherit' }}>
                <div style={{ fontSize: 11, fontWeight: 600, color: look.fg, textTransform: 'uppercase', letterSpacing: 0.3 }}>{look.label}</div>
                <div style={{ fontSize: 13, fontWeight: 600, marginTop: 1, color: 'var(--neutral-fg-1)' }}>{e.message}</div>
                <div style={{ fontSize: 12, color: 'var(--neutral-fg-3)', marginTop: 2 }}>{e.deviceName} · just now</div>
              </Link>
              <button
                aria-label="Dismiss"
                onClick={() => setToasts(t => t.filter(x => x.id !== e.id))}
                style={{ background: 'none', border: 0, color: 'var(--neutral-fg-3)', cursor: 'pointer', alignSelf: 'flex-start', padding: 2 }}
              >
                <IconX size={14} />
              </button>
            </motion.div>
          )
        })}
      </AnimatePresence>
    </div>
  )
}
