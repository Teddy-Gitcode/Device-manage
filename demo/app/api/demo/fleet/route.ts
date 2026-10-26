import { NextResponse } from 'next/server'
import { fleetSummary } from '@/lib/demo/api'

export function GET() {
  return NextResponse.json(fleetSummary())
}
