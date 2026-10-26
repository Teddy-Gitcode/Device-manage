/* The demo's backend: answers the Django API from recorded fixtures.
 *
 * The fixtures are a fictional fleet (scratch DB, see tools/seed.py), recorded
 * from the real API so every field has the shape the UI expects. Lists are
 * stored whole and filtered here; writes succeed and echo, but nothing is
 * kept, so every visitor sees the same fleet. */
import fixtureData from '../demo-fixtures.json'

export const DEMO_API = 'https://demo-api.fleettracker.invalid/api'
export const DEMO_TOKEN = 'demo-token'
export const isDemoApi = (href: string) => href.startsWith(DEMO_API)

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Row = Record<string, any>

/* Dates move with time: everything shifts forward by the whole days since
 * recording, so "today" in the fixtures is always today. */
const RECORDED_AT = Date.parse('2026-10-26T11:50:00Z')
const DAY_MS = 86_400_000
const ISO_DATETIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$/
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/

function shiftDates<T>(data: T): T {
  const days = Math.max(0, Math.floor((Date.now() - RECORDED_AT) / DAY_MS))
  if (!days) return data
  const offset = days * DAY_MS
  return JSON.parse(JSON.stringify(data), (_key, value) => {
    if (typeof value !== 'string') return value
    if (ISO_DATETIME.test(value)) return new Date(Date.parse(value) + offset).toISOString()
    if (ISO_DATE.test(value)) return new Date(Date.parse(value + 'T00:00:00Z') + offset).toISOString().slice(0, 10)
    return value
  })
}

let cache: { day: number; fx: typeof fixtureData } | null = null
function fx() {
  const day = Math.floor(Date.now() / DAY_MS)
  if (!cache || cache.day !== day) cache = { day, fx: shiftDates(fixtureData) }
  return cache.fx
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

/** DRF's page shape with every row on one page: the UI follows `next`, and
 *  there is none. */
const page = (rows: Row[]) => json({ count: rows.length, next: null, previous: null, results: rows })

function filterRows(rows: Row[], q: URLSearchParams, keys: string[]) {
  let out = rows
  for (const key of keys) {
    const want = q.get(key)
    if (want !== null) out = out.filter((r) => String(r[key]).toLowerCase() === want.toLowerCase())
  }
  const ordering = q.get('ordering')
  if (ordering) {
    const desc = ordering.startsWith('-')
    const field = ordering.replace(/^-/, '')
    out = [...out].sort((a, b) => (a[field] > b[field] ? 1 : a[field] < b[field] ? -1 : 0) * (desc ? -1 : 1))
  }
  return out
}

function search(rows: Row[], q: URLSearchParams, fields: string[]) {
  const term = q.get('search')?.toLowerCase()
  return term ? rows.filter((r) => fields.some((f) => String(r[f] ?? '').toLowerCase().includes(term))) : rows
}

const parse = (body: string | null): Row => {
  try {
    return body ? JSON.parse(body) : {}
  } catch {
    return {}
  }
}

const user = () => {
  const me = fx().me as Row
  return { token: DEMO_TOKEN, username: me.username, email: me.email, first_name: me.first_name, last_name: me.last_name, role: me.role }
}

export async function demoApi(method: string, href: string, body: string | null): Promise<Response> {
  const url = new URL(href)
  const path = url.pathname.replace(/^\/api/, '').replace(/\/?$/, '/')
  const q = url.searchParams
  const data = fx()
  const printers = data.printers as Row[]

  // ── Printers ────────────────────────────────────────────────────────────────
  if (path === '/devices/printers/') {
    if (method === 'POST') return json({ ...parse(body), id: 900, health_score: 100, consumables: [], latest_supply_levels: [] }, 201)
    return page(search(filterRows(printers, q, ['current_status', 'device_health']), q, ['ip_address', 'name', 'model_name', 'location']))
  }
  if (path === '/devices/printers/sre-signals/') return json(data.sre_signals)
  if (path === '/devices/printers/poll/') return json({ status: 'started', message: 'Polling in progress.', task_id: 'demo' }, 202)
  if (path === '/devices/printers/discover/') return json({ status: 'started', message: 'Discovery in progress.', task_id: 'demo' }, 202)
  if (path === '/devices/printers/test-page-all/') {
    const results = Object.fromEntries(printers.map((p) => [p.ip_address, { ok: p.device_health !== 5, message: 'Demo: no page was printed' }]))
    const sent = printers.filter((p) => p.device_health !== 5).length
    return json({ status: 'done', sent, failed: printers.length - sent, total: printers.length, results })
  }
  let m = path.match(/^\/devices\/printers\/(\d+)\/(refresh|test-page)?\/?$/)
  if (m) {
    const [, id, act] = m
    const detail = (data.printer_detail as Record<string, Row>)[id]
    if (!detail) return json({ detail: 'Not found.' }, 404)
    if (act === 'refresh') return json({ status: 'started', message: `Refreshing ${detail.name}…`, task_id: 'demo' }, 202)
    if (act === 'test-page') return json({ status: 'sent', message: `Demo: a test page would go to ${detail.name} (${detail.ip_address})` })
    if (method === 'PATCH' || method === 'PUT') return json({ ...detail, ...parse(body) })
    if (method === 'DELETE') return new Response(null, { status: 204 })
    return json(detail)
  }

  // ── History ─────────────────────────────────────────────────────────────────
  if (path === '/devices/logs/') return page(filterRows(data.logs as Row[], q, ['printer', 'event_type']))
  if (path === '/devices/daily-stats/') return page(filterRows(data.daily_stats as Row[], q, ['printer', 'date']))
  if (path === '/devices/consumables/') {
    let rows = filterRows(data.consumables as Row[], q, ['printer', 'category', 'status', 'color', 'type'])
    if (q.get('is_low') === 'true') rows = rows.filter((r) => r.is_low)
    if (q.get('is_empty') === 'true') rows = rows.filter((r) => r.is_empty)
    return page(search(rows, q, ['name', 'part_number', 'serial_number', 'supplier']))
  }
  if (path === '/devices/print-jobs/user-stats/') return json(data.user_stats)
  if (path === '/devices/print-jobs/') return page(filterRows(data.print_jobs as Row[], q, ['printer', 'username']))
  if (path === '/devices/settings/alert/') return json(method === 'GET' ? data.alert_config : { ...data.alert_config, ...parse(body) })

  // ── Accounts ────────────────────────────────────────────────────────────────
  // Any username and password signs in as the demo admin.
  if (path === '/auth/login/' || path === '/auth/register/') return json(user())
  if (path === '/auth/logout/') return json({ detail: 'Logged out.' })
  if (path === '/auth/me/') return json(method === 'GET' ? data.me : { ...data.me, ...parse(body) })
  if (path === '/auth/change-password/') return json({ detail: 'Password changed.' })
  if (path === '/auth/users/') return json(data.users)
  if (path === '/auth/users/create/') return json({ id: 900, is_active: true, date_joined: new Date().toISOString(), last_login: null, ...parse(body) }, 201)
  m = path.match(/^\/auth\/users\/(\d+)\/$/)
  if (m) {
    const found = (data.users as Row[]).find((u) => String(u.id) === m![1])
    if (!found) return json({ error: 'User not found.' }, 404)
    if (method === 'DELETE') return json({ detail: 'User deleted.' })
    return json({ ...found, ...parse(body) })
  }

  return json({ detail: 'Not found.' }, 404)
}

/** Just enough of each printer for the browser's event simulator. */
export function fleetSummary() {
  return (fx().printers as Row[]).map((p) => ({
    id: String(p.id),
    name: p.name as string,
    model: p.model_name as string,
    location: p.location as string,
    health: p.device_health as number,
    alerts: (p.active_alerts_current ?? []) as string[],
    toners: ((p.latest_supply_levels ?? []) as Row[])
      .filter((s) => s.category === 'Toner')
      .map((s) => ({ name: s.name as string, level: s.level_percent as number })),
  }))
}
