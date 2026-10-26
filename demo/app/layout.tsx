import type { Metadata } from 'next'
import { AuthProvider } from '@/components/providers/AuthProvider'
import { AppShell }     from '@/components/layout/AppShell'
import './globals.css'
// Answers API calls from the demo fixtures; see lib/demo/api.ts.
import '@/lib/demo/server-fetch'

export const metadata: Metadata = {
  title: 'Fleet Tracker',
  description: 'Printer fleet monitoring: status, toner, jams and print jobs across every make and model',
}

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <AuthProvider>
          <AppShell>
            {children}
          </AppShell>
        </AuthProvider>
      </body>
    </html>
  )
}
