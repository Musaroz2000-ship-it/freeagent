import { useEffect, useRef, useState } from 'react'
import type { Message } from '../types'
import { timeAgo } from './ui'

export default function ChatPanel({
  messages,
  busy,
  disabled,
  placeholder,
  onSend,
}: {
  messages: Message[]
  busy: boolean
  disabled?: boolean
  placeholder: string
  onSend: (text: string) => void
}) {
  const [text, setText] = useState('')
  const logRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    logRef.current?.scrollTo({ top: logRef.current.scrollHeight })
  }, [messages.length])

  const submit = (event: React.FormEvent) => {
    event.preventDefault()
    const value = text.trim()
    if (!value || busy) return
    setText('')
    onSend(value)
  }

  return (
    <div className="col" style={{ gap: 10, height: '100%' }}>
      <div className="chat-log" ref={logRef}>
        {messages.length === 0 && (
          <div className="muted small">
            Describe what to build. Example: “Create a complete online store with product categories, a
            shopping cart, authentication and an admin dashboard.”
          </div>
        )}
        {messages.map((message) => (
          <div key={message.id} className={`msg ${message.role === 'user' ? 'user' : 'assistant'}`}>
            <div className="who">
              {message.role === 'user' ? 'you' : 'free-ares'} · {timeAgo(message.created_at)}
            </div>
            {message.body}
          </div>
        ))}
      </div>
      <form className="row" onSubmit={submit} style={{ alignItems: 'flex-end' }}>
        <textarea
          className="textarea"
          style={{ minHeight: 52, maxHeight: 160 }}
          value={text}
          placeholder={placeholder}
          disabled={disabled}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              submit(e as unknown as React.FormEvent)
            }
          }}
        />
        <button className="btn primary" type="submit" disabled={busy || disabled || !text.trim()}>
          {busy ? 'Working…' : 'Send'}
        </button>
      </form>
    </div>
  )
}
