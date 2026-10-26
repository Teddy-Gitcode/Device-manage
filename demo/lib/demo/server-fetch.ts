/* Server-side fetch patch: requests to DEMO_API are answered by ./api, the
 * rest go out as normal. Installed from instrumentation.ts (route handlers,
 * server components) and imported by the root layout as a backstop. */
import { demoApi, isDemoApi } from './api'

const FLAG = Symbol.for('fleettracker.demoFetch')

export function installDemoFetch() {
  const g = globalThis as typeof globalThis & { [FLAG]?: boolean }
  if (g[FLAG]) return
  g[FLAG] = true
  const network = globalThis.fetch

  globalThis.fetch = async function demoFetch(input: RequestInfo | URL, init?: RequestInit) {
    const href = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
    if (!isDemoApi(href)) return network(input, init)
    const request = new Request(href, input instanceof Request ? input : init)
    const body = request.method === 'GET' || request.method === 'HEAD' ? null : await request.text()
    return demoApi(request.method, href, body)
  } as typeof fetch
}

installDemoFetch()
