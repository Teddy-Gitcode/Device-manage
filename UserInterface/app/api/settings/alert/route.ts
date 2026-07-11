import { NextRequest, NextResponse } from 'next/server'

const BASE  = process.env.API_URL   ?? 'http://localhost:8000/api'
const TOKEN = process.env.API_TOKEN ?? ''
const HDR   = { Authorization: `Token ${TOKEN}`, 'Content-Type': 'application/json' }

export async function GET() {
  try {
    const res  = await fetch(`${BASE}/devices/settings/alert/`, { headers: HDR })
    const data = await res.json()
    return NextResponse.json(data, { status: res.status })
  } catch {
    return NextResponse.json({ error: 'Backend unreachable' }, { status: 502 })
  }
}

export async function PATCH(req: NextRequest) {
  try {
    const body = await req.json()
    const res  = await fetch(`${BASE}/devices/settings/alert/`, {
      method: 'PATCH',
      headers: HDR,
      body: JSON.stringify(body),
    })
    const data = await res.json()
    return NextResponse.json(data, { status: res.status })
  } catch {
    return NextResponse.json({ error: 'Backend unreachable' }, { status: 502 })
  }
}
