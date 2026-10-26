import { NextRequest, NextResponse } from 'next/server'

const PUBLIC_PATHS = ['/login', '/register']

export function middleware(req: NextRequest) {
  const { pathname } = req.nextUrl

  if (PUBLIC_PATHS.some(p => pathname.startsWith(p))) {
    return NextResponse.next()
  }

  // Demo: no login wall. A first visit is signed in as the demo admin; the
  // browser side stores the matching user (see AuthProvider).
  const token = req.cookies.get('fleet_auth_token')?.value
  if (!token) {
    const res = NextResponse.next()
    res.cookies.set('fleet_auth_token', 'demo-token', { path: '/', sameSite: 'lax' })
    return res
  }

  return NextResponse.next()
}

export const config = {
  matcher: ['/((?!_next/static|_next/image|favicon.ico|api/).*)'],
}
