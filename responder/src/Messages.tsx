import { useState } from 'react'
import { SendHorizontal } from 'lucide-react'
import { AnimatedList } from '@/components/ui/animated-list'
import { Badge } from '@/components/ui/badge'
import { Composer, ComposerActions, ComposerInput, ComposerSubmit } from '@/components/ui/composer'
import { Drawer, DrawerHeader, DrawerPanel, DrawerPopup, DrawerTitle } from '@/components/ui/drawer'
import { getComposerText, type ComposerValue } from '@/lib/composer-document'
import type { Message } from './api'

const QUICK_REPLIES = ['On my way', 'Arrived at scene', 'Patient on board', 'Need backup']

type Props = {
  open: boolean
  onOpenChange: (open: boolean) => void
  messages: Message[]
  me: string
  onSend: (body: string) => Promise<void>
}

export function Messages({ open, onOpenChange, messages, me, onSend }: Props) {
  const [value, setValue] = useState<ComposerValue>([])
  const [error, setError] = useState<string | null>(null)

  async function send(body: string) {
    body = body.trim()
    if (!body) return
    setError(null)
    try {
      await onSend(body)
      setValue([])
    } catch {
      setError('Not sent. Check your connection and try again.')
    }
  }

  return (
    <Drawer open={open} onOpenChange={onOpenChange}>
      <DrawerPopup showBar>
        <DrawerHeader>
          <DrawerTitle>Dispatch messages</DrawerTitle>
        </DrawerHeader>
        <DrawerPanel className="space-y-3">
          <div className="flex flex-wrap gap-2">
            {QUICK_REPLIES.map((q) => (
              <Badge key={q} variant="outline" render={<button type="button" onClick={() => send(q)} />} className="h-8 px-3 text-sm">
                {q}
              </Badge>
            ))}
          </div>
          <Composer value={value} onValueChange={setValue} onSubmit={(v) => send(getComposerText(v))}>
            <ComposerInput placeholder="Message dispatch…" aria-label="Message dispatch" />
            <ComposerActions>
              <span />
              <ComposerSubmit aria-label="Send" className="grid size-8 place-items-center rounded-full bg-blue-600 text-white disabled:opacity-40">
                <SendHorizontal className="size-4" aria-hidden />
              </ComposerSubmit>
            </ComposerActions>
          </Composer>
          {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
          {messages.length === 0 ? (
            <p className="py-6 text-center text-sm text-zinc-500">No messages yet</p>
          ) : (
            <AnimatedList delay={60} className="items-stretch gap-2">
              {messages.map((m) => (
                <div key={m.id} className={`rounded-2xl px-3 py-2 text-sm ${m.from === me ? 'ml-10 bg-blue-600 text-white' : 'mr-10 bg-zinc-100'}`}>
                  <p className={`text-xs ${m.from === me ? 'text-blue-100' : 'text-zinc-500'}`}>
                    {m.from === me ? 'You' : m.role === 'responder' ? m.from : 'Dispatch'} ·{' '}
                    {new Date(m.created_at).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })}
                  </p>
                  <p>{m.body}</p>
                </div>
              ))}
            </AnimatedList>
          )}
        </DrawerPanel>
      </DrawerPopup>
    </Drawer>
  )
}
