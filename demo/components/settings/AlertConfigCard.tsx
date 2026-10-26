'use client'
import { useState, useEffect } from 'react'
import { IconBell } from '@/components/ui/Icons'

type SaveState = 'idle' | 'saving' | 'saved' | 'error'

export function AlertConfigCard() {
  const [recipients,   setRecipients]   = useState('')
  const [threshold,    setThreshold]    = useState('10')
  const [fromEmail,    setFromEmail]    = useState('')
  const [smtpUser,     setSmtpUser]     = useState('')
  const [smtpPassword, setSmtpPassword] = useState('')
  const [pwSet,        setPwSet]        = useState(false)
  const [showPw,       setShowPw]       = useState(false)
  const [saveState,    setSaveState]    = useState<SaveState>('idle')
  const [errMsg,       setErrMsg]       = useState('')
  const [loading,      setLoading]      = useState(true)

  useEffect(() => {
    fetch('/api/settings/alert')
      .then(r => r.json())
      .then(d => {
        setRecipients(d.recipients ?? '')
        setThreshold(String(d.low_toner_threshold ?? 10))
        setFromEmail(d.from_email ?? '')
        setSmtpUser(d.smtp_user ?? '')
        setPwSet(!!d.smtp_password_set)
      })
      .finally(() => setLoading(false))
  }, [])

  async function save(e: React.FormEvent) {
    e.preventDefault()
    setSaveState('saving')
    setErrMsg('')
    try {
      const body: Record<string, unknown> = {
        recipients,
        low_toner_threshold: Number(threshold),
        from_email: fromEmail,
        smtp_user: smtpUser,
      }
      if (smtpPassword) body.smtp_password = smtpPassword
      const res = await fetch('/api/settings/alert', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
      if (!res.ok) {
        const d = await res.json()
        setErrMsg(d.error ?? 'Save failed')
        setSaveState('error')
      } else {
        const d = await res.json()
        setPwSet(!!d.smtp_password_set)
        setSmtpPassword('')
        setSaveState('saved')
        setTimeout(() => setSaveState('idle'), 2500)
      }
    } catch {
      setErrMsg('Network error')
      setSaveState('error')
    }
  }

  const labelStyle: React.CSSProperties = { fontSize: 13, fontWeight: 500 }
  const descStyle:  React.CSSProperties = { fontSize: 11, color: 'var(--neutral-fg-3)', marginTop: 2 }
  const inputStyle: React.CSSProperties = {
    height: 28, padding: '0 10px', fontSize: 12,
    border: '1px solid var(--neutral-stroke-1)',
    borderRadius: 'var(--radius-control)',
    background: 'var(--neutral-bg-2)',
    color: 'var(--neutral-fg-1)',
    outline: 'none',
    minWidth: 220,
  }
  const rowStyle: React.CSSProperties = {
    display: 'flex', alignItems: 'flex-start', gap: 16,
    padding: '10px 0', borderBottom: '1px solid var(--neutral-stroke-divider)',
  }
  const Skeleton = () => (
    <div style={{ ...inputStyle, display: 'flex', alignItems: 'center', color: 'var(--neutral-fg-3)', opacity: 0.6 }}>…</div>
  )

  return (
    <div className="card stagger" style={{ padding: '14px 16px', '--i': 3 } as React.CSSProperties}>
      <div className="card-head">
        <div className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
          <IconBell size={14} />
          Alerts &amp; notifications
        </div>
      </div>

      <form onSubmit={save}>
        {/* Recipients */}
        <div style={rowStyle}>
          <div style={{ flex: 1 }}>
            <div style={labelStyle}>Alert recipients</div>
            <div style={descStyle}>Comma-separated email addresses</div>
          </div>
          <div style={{ flexShrink: 0 }}>
            {loading ? <Skeleton /> : (
              <input
                type="text"
                value={recipients}
                onChange={e => setRecipients(e.target.value)}
                placeholder="email1@example.com,email2@example.com"
                style={{ ...inputStyle, minWidth: 280 }}
              />
            )}
          </div>
        </div>

        {/* From address */}
        <div style={rowStyle}>
          <div style={{ flex: 1 }}>
            <div style={labelStyle}>From address</div>
            <div style={descStyle}>What recipients see in the From field</div>
          </div>
          <div style={{ flexShrink: 0 }}>
            {loading ? <Skeleton /> : (
              <input
                type="email"
                value={fromEmail}
                onChange={e => setFromEmail(e.target.value)}
                placeholder="alerts@example.com"
                style={{ ...inputStyle, minWidth: 240 }}
              />
            )}
          </div>
        </div>

        {/* Mail account (SMTP user) */}
        <div style={rowStyle}>
          <div style={{ flex: 1 }}>
            <div style={labelStyle}>Mail account</div>
            <div style={descStyle}>Gmail address used to send (SMTP login)</div>
          </div>
          <div style={{ flexShrink: 0 }}>
            {loading ? <Skeleton /> : (
              <input
                type="email"
                value={smtpUser}
                onChange={e => setSmtpUser(e.target.value)}
                placeholder="yourapp@gmail.com"
                style={{ ...inputStyle, minWidth: 240 }}
              />
            )}
          </div>
        </div>

        {/* App password */}
        <div style={rowStyle}>
          <div style={{ flex: 1 }}>
            <div style={labelStyle}>App password</div>
            <div style={descStyle}>
              {pwSet ? 'Password is set — enter a new value to replace it' : 'Gmail App Password (16 chars)'}
            </div>
          </div>
          <div style={{ flexShrink: 0, display: 'flex', gap: 6 }}>
            {loading ? <Skeleton /> : (
              <>
                <input
                  type={showPw ? 'text' : 'password'}
                  value={smtpPassword}
                  onChange={e => setSmtpPassword(e.target.value)}
                  placeholder={pwSet ? '••••••••••••••••' : 'Enter app password'}
                  style={{ ...inputStyle, minWidth: 200 }}
                  autoComplete="new-password"
                />
                <button
                  type="button"
                  onClick={() => setShowPw(p => !p)}
                  style={{
                    height: 28, padding: '0 10px', fontSize: 11,
                    border: '1px solid var(--neutral-stroke-1)',
                    borderRadius: 'var(--radius-control)',
                    background: 'var(--neutral-bg-2)',
                    color: 'var(--neutral-fg-3)',
                    cursor: 'pointer',
                  }}
                >
                  {showPw ? 'Hide' : 'Show'}
                </button>
              </>
            )}
          </div>
        </div>

        {/* Low toner threshold */}
        <div style={rowStyle}>
          <div style={{ flex: 1 }}>
            <div style={labelStyle}>Low toner threshold</div>
            <div style={descStyle}>Trigger alert when toner drops below this (%)</div>
          </div>
          <div style={{ flexShrink: 0 }}>
            {loading ? <Skeleton /> : (
              <input
                type="number"
                min={1} max={100}
                value={threshold}
                onChange={e => setThreshold(e.target.value)}
                style={{ ...inputStyle, minWidth: 80 }}
              />
            )}
          </div>
        </div>

        {/* Email backend (read-only) */}
        <div style={{ ...rowStyle, borderBottom: 'none' }}>
          <div style={{ flex: 1 }}>
            <div style={labelStyle}>Email backend</div>
            <div style={descStyle}>smtp.gmail.com:587 (STARTTLS)</div>
          </div>
          <div style={{ flexShrink: 0 }}>
            <input defaultValue="Gmail SMTP" disabled style={{ ...inputStyle, opacity: 0.5 }} />
          </div>
        </div>

        {/* Save row */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, paddingTop: 12 }}>
          <button type="submit" className="btn primary" disabled={saveState === 'saving' || loading}>
            {saveState === 'saving' ? 'Saving…' : 'Save alerts'}
          </button>
          {saveState === 'saved' && <span style={{ fontSize: 12, color: 'var(--success)' }}>Saved</span>}
          {saveState === 'error' && <span style={{ fontSize: 12, color: 'var(--danger)' }}>{errMsg}</span>}
        </div>
      </form>
    </div>
  )
}
