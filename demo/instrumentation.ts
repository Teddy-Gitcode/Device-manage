export async function register() {
  if (process.env.NEXT_RUNTIME === 'nodejs') {
    const { installDemoFetch } = await import('./lib/demo/server-fetch')
    installDemoFetch()
  }
}
