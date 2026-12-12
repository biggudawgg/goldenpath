import { useState, type FormEvent } from 'react'
import { Ambulance } from 'lucide-react'
import { Input } from '@/components/ui/input'
import { ShimmerButton } from '@/components/ui/shimmer-button'
import { HttpError, login, type Session } from './api'

export function Login({ onLogin }: { onLogin: (s: Session) => void }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const s = await login(username.trim(), password)
      if (s.role !== 'responder' || !s.vehicle_id) {
        setError('This page is for vehicle crews. Dispatchers use the dashboard.')
        return
      }
      onLogin(s)
    } catch (err) {
      setError(err instanceof HttpError && err.status === 401 ? 'Wrong username or password' : 'Cannot reach the server')
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="flex min-h-dvh items-center justify-center bg-gradient-to-b from-sky-50 to-violet-100 p-6">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-3xl bg-white/90 p-6 shadow-xl backdrop-blur">
        <div className="flex items-center gap-3">
          <div className="grid size-11 place-items-center rounded-2xl bg-red-500 text-white">
            <Ambulance className="size-6" aria-hidden />
          </div>
          <div>
            <h1 className="text-lg font-semibold">GoldenPath</h1>
            <p className="text-sm text-zinc-500">Crew sign-in</p>
          </div>
        </div>
        <label className="block space-y-1.5">
          <span className="text-sm font-medium">Username</span>
          <Input autoComplete="username" autoCapitalize="none" value={username} onChange={(e) => setUsername(e.target.value)} required />
        </label>
        <label className="block space-y-1.5">
          <span className="text-sm font-medium">Password</span>
          <Input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
        </label>
        {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
        <ShimmerButton type="submit" disabled={busy} className="w-full" background="#ef4444">
          {busy ? 'Signing in…' : 'Sign in'}
        </ShimmerButton>
      </form>
    </main>
  )
}
