import { NextRequest, NextResponse } from 'next/server'

const BASE  = process.env.API_URL   ?? 'http://localhost:8000/api'
const TOKEN = process.env.API_TOKEN ?? ''

export async function POST(_req: NextRequest, { params }: { params: { id: string } }) {
  try {
    const res  = await fetch(`${BASE}/devices/printers/${params.id}/test-page/`, {
      method:  'POST',
      headers: { Authorization: `Token ${TOKEN}`, 'Content-Type': 'application/json' },
    })
    const data = await res.json()
    return NextResponse.json(data, { status: res.status })
  } catch {
    return NextResponse.json({ error: 'Backend unreachable' }, { status: 502 })
  }
}
