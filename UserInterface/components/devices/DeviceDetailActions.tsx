'use client'
import { useState } from 'react'
import { useRouter } from 'next/navigation'
import { IconRefresh, IconEdit, IconTrash, IconCheck, IconX, IconPrinter } from '@/components/ui/Icons'
import { EditDeviceModal } from './EditDeviceModal'
import type { Device } from '@/lib/types'

type Toast = { msg: string; ok: boolean } | null

export function DeviceDetailActions({ device }: { device: Device }) {
  const router = useRouter()

  const [editOpen,    setEditOpen]    = useState(false)
  const [refreshing,  setRefreshing]  = useState(false)
  const [testing,     setTesting]     = useState(false)
  const [toast,       setToast]       = useState<Toast>(null)

  function showToast(msg: string, ok: boolean) {
    setToast({ msg, ok })
    setTimeout(() => setToast(null), 3500)
  }

  async function handleRefresh() {
    if (refreshing) return
    setRefreshing(true)
    try {
      const res = await fetch(`/api/devices/${device.id}/refresh`, { method: 'POST' })
      if (res.ok) {
        showToast('Refreshing toner & supply levels — updating in ~10s', true)
        setTimeout(() => router.refresh(), 10000)
      } else {
        showToast('Refresh failed — check backend logs', false)
      }
    } catch {
      showToast('Network error', false)
    }
    setRefreshing(false)
  }

  async function handleTestPage() {
    if (testing) return
    if (!window.confirm(`Send a test page to "${device.name}"?`)) return
    setTesting(true)
    try {
      const res  = await fetch(`/api/devices/${device.id}/test-page`, { method: 'POST' })
      const data = await res.json()
      if (res.ok) {
        showToast(data.message ?? 'Test page sent', true)
      } else {
        showToast(data.message ?? 'Test print failed', false)
      }
    } catch {
      showToast('Network error', false)
    }
    setTesting(false)
  }

  return (
    <>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        <button
          className="btn secondary small"
          style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
          onClick={handleRefresh}
          disabled={refreshing}
          title="Force an immediate toner & supply read from the printer"
        >
          <IconRefresh size={13} style={{ animation: refreshing ? 'spin 0.75s linear infinite' : undefined }} />
          {refreshing ? 'Refreshing…' : 'Refresh toner'}
        </button>
        <button
          className="btn secondary small"
          style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
          onClick={handleTestPage}
          disabled={testing}
        >
          <IconPrinter size={13} style={{ animation: testing ? 'pulse 1s ease-in-out infinite' : undefined }} />
          {testing ? 'Printing…' : 'Test print'}
        </button>
        <button
          className="btn secondary small"
          style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
          onClick={() => setEditOpen(true)}
        >
          <IconEdit size={13} /> Edit
        </button>
      </div>

      {editOpen && (
        <EditDeviceModal
          device={device}
          onClose={() => setEditOpen(false)}
          onSuccess={label => {
            showToast(`"${label}" updated`, true)
            router.refresh()
          }}
          onDeleted={() => {
            showToast('Device deleted', true)
            router.push('/devices')
          }}
        />
      )}

      {toast && (
        <div className={'action-toast' + (toast.ok ? '' : ' error')}>
          {toast.ok ? <IconCheck size={13} /> : <IconX size={13} />}
          {toast.msg}
        </div>
      )}
    </>
  )
}
