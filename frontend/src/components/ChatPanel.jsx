import React, { useEffect, useRef, useState } from 'react'
import { Send, Sparkles, Loader2, AlertCircle, Utensils } from 'lucide-react'
import ToolTrace from './ToolTrace'

const STARTER_PROMPTS = [
  'Order something spicy under ₹300 that arrives in 30 minutes, no peanuts',
  'Get me a light Jain lunch',
  'Show me my cart',
  'Where is my order?',
]

function SimpleMarkdown({ text }) {
  // Lightweight safe renderer for bold, inline code, and bullet lines (no dangerouslySetInnerHTML).
  const lines = (text || '').split('\n')
  return (
    <div className="space-y-1.5 text-sm leading-relaxed">
      {lines.map((line, i) => {
        if (!line.trim()) return <div key={i} className="h-1" />
        const isBullet = /^\s*[-*•]\s+/.test(line)
        const content = isBullet ? line.replace(/^\s*[-*•]\s+/, '') : line
        const parts = content.split(/(\*\*[^*]+\*\*|`[^`]+`)/g)
        const rendered = parts.map((p, j) => {
          if (p.startsWith('**') && p.endsWith('**')) {
            return <strong key={j} className="font-semibold text-stone-900">{p.slice(2, -2)}</strong>
          }
          if (p.startsWith('`') && p.endsWith('`')) {
            return (
              <code key={j} className="px-1 py-0.5 rounded bg-stone-100 text-stone-800 font-mono text-xs">
                {p.slice(1, -1)}
              </code>
            )
          }
          return <span key={j}>{p}</span>
        })
        return isBullet ? (
          <div key={i} className="flex items-start gap-2 pl-1">
            <span className="text-orange-500 font-bold leading-5">•</span>
            <span>{rendered}</span>
          </div>
        ) : (
          <p key={i}>{rendered}</p>
        )
      })}
    </div>
  )
}

export default function ChatPanel({
  user,
  messages,
  streaming,
  chatError,
  geminiConfigured,
  onSendMessage,
  cart,
  preview,
}) {
  const [input, setInput] = useState('')
  const bottomRef = useRef(null)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, streaming])

  const submit = (text) => {
    const trimmed = (text ?? input).trim()
    if (!trimmed || streaming) return
    setInput('')
    onSendMessage(trimmed)
  }

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      submit()
    }
  }

  const cartBlocked = Boolean(cart?.order_blocked)
  const hasCartItems = (cart?.item_count || 0) > 0
  const previewMismatch = Boolean(
    preview &&
      (
        (cart?.active_confirmation_id && preview.confirmation_id !== cart.active_confirmation_id) ||
        (preview.cart_version != null && cart?.version != null && preview.cart_version !== cart.version) ||
        (preview.total != null && cart?.total != null && Math.abs(Number(preview.total) - Number(cart.total)) > 0.005)
      )
  )
  const expiresAt = preview?.expires_at || cart?.active_confirmation_expires_at
  const isExpired = Boolean(expiresAt && new Date(expiresAt).getTime() <= Date.now())
  const hasPendingConfirmation =
    !cartBlocked &&
    !previewMismatch &&
    !isExpired &&
    Boolean(preview?.confirmation_id || cart?.active_confirmation_id)
  const needsHighValue = Boolean(preview?.requires_high_value_confirm || cart?.requires_high_value_confirm)
  const payableTotal = Number(preview && !previewMismatch ? preview.total : cart?.total || 0).toFixed(2)

  return (
    <main className="flex-1 flex flex-col min-w-0 h-full bg-stone-50">
      {/* Top header */}
      <header className="h-14 px-5 border-b border-stone-200 bg-white/90 backdrop-blur flex items-center justify-between shrink-0">
        <div className="flex items-center gap-2">
          <Sparkles className="w-4 h-4 text-orange-600" />
          <h2 className="font-semibold text-sm text-stone-900">Genie Assistant</h2>
          <span className="hidden sm:inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-medium bg-emerald-50 text-emerald-700 border border-emerald-200">
            MCP Connected · /mcp
          </span>
        </div>
        <div className="text-xs text-stone-500">
          {user?.profile?.diet?.toUpperCase()} · {user?.profile?.city}
        </div>
      </header>

      {/* Messages area */}
      <div className="flex-1 overflow-y-auto px-4 md:px-6 py-6">
        <div className="max-w-3xl mx-auto space-y-5">
          {!geminiConfigured && (
            <div className="p-3.5 rounded-2xl bg-amber-50 border border-amber-200 text-amber-900 text-xs flex items-start gap-2.5">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-amber-600" />
              <div>
                <strong>GEMINI_API_KEY is not set on the backend.</strong> Add your key to <code className="bg-amber-100 px-1 rounded">.env</code> and restart uvicorn to enable AI chat. All Commerce REST APIs and the <code className="bg-amber-100 px-1 rounded">/mcp</code> server are active right now.
              </div>
            </div>
          )}

          {messages.length === 0 && (
            <div className="py-10 text-center">
              <div className="w-16 h-16 mx-auto rounded-3xl bg-gradient-to-br from-orange-500 to-amber-500 text-white flex items-center justify-center shadow-lg shadow-orange-500/20 mb-4">
                <Utensils className="w-8 h-8" />
              </div>
              <h3 className="text-2xl font-bold text-stone-900">
                What are you craving today, {user?.name?.split(' ')[0] || 'foodie'}?
              </h3>
              <p className="text-sm text-stone-500 mt-2 max-w-md mx-auto">
                I search real menus over MCP, enforce your dietary & allergen rules in backend code, and always preview before ordering.
              </p>

              <div className="mt-7 grid sm:grid-cols-2 gap-2.5 max-w-2xl mx-auto text-left">
                {STARTER_PROMPTS.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    onClick={() => submit(prompt)}
                    className="p-3.5 rounded-2xl bg-white border border-stone-200 hover:border-orange-300 hover:bg-orange-50/40 text-xs text-stone-700 font-medium transition shadow-sm"
                  >
                    “{prompt}”
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((msg, idx) => {
            const isUser = msg.role === 'user'
            return (
              <div
                key={msg.id || idx}
                className={`flex ${isUser ? 'justify-end' : 'justify-start'}`}
              >
                <div className={`max-w-[85%] ${isUser ? '' : 'w-full'}`}>
                  {!isUser && <ToolTrace toolCalls={msg.tool_calls || []} />}
                  {(msg.content || isUser) && (
                    <div
                      className={`rounded-2xl px-4 py-3 shadow-sm ${
                        isUser
                          ? 'bg-orange-600 text-white text-sm rounded-br-md'
                          : 'bg-white text-stone-800 border border-stone-200 rounded-bl-md'
                      }`}
                    >
                      {isUser ? (
                        <p className="whitespace-pre-wrap">{msg.content}</p>
                      ) : (
                        <SimpleMarkdown text={msg.content} />
                      )}
                    </div>
                  )}
                </div>
              </div>
            )
          })}

          {streaming && (
            <div className="flex items-center gap-2 text-xs text-stone-500">
              <Loader2 className="w-3.5 h-3.5 animate-spin text-orange-500" />
              Genie is calling MCP tools & composing reply…
            </div>
          )}

          {chatError && (
            <div className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-xs flex items-start gap-2">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{chatError}</span>
            </div>
          )}

          <div ref={bottomRef} />
        </div>
      </div>

      {/* Quick state-aware suggestion chips */}
      {!streaming && (cartBlocked || hasPendingConfirmation || hasCartItems) && (
        <div className="px-4 md:px-6 pb-2">
          <div className="max-w-3xl mx-auto flex flex-wrap items-center gap-2">
            {cartBlocked ? (
              <>
                <button
                  onClick={() => submit('Remove the incompatible item from my cart')}
                  className="px-3.5 py-1.5 rounded-full bg-rose-600 hover:bg-rose-700 text-white text-xs font-semibold shadow-sm transition"
                >
                  Remove incompatible item
                </button>
                <button
                  onClick={() => submit('Replace the incompatible item with a safe option')}
                  className="px-3.5 py-1.5 rounded-full bg-white hover:bg-stone-100 border border-stone-200 text-stone-700 text-xs font-medium transition"
                >
                  Replace with safe option
                </button>
                <button
                  onClick={() => submit('Show me my cart')}
                  className="px-3.5 py-1.5 rounded-full bg-white hover:bg-stone-100 border border-stone-200 text-stone-700 text-xs font-medium transition"
                >
                  Show me my cart
                </button>
              </>
            ) : hasPendingConfirmation ? (
              <>
                <button
                  onClick={() =>
                    onSendMessage(
                      needsHighValue
                        ? `Yes, I explicitly confirm placing this high-value order of ₹${payableTotal}.`
                        : `Yes, please confirm and place my order for ₹${payableTotal}.`,
                      needsHighValue
                    )
                  }
                  className="px-3.5 py-1.5 rounded-full bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold shadow-sm transition"
                >
                  {needsHighValue
                    ? `Confirm High-Value Order (₹${payableTotal})`
                    : `Yes, place my order (₹${payableTotal})`}
                </button>
                <button
                  onClick={() => submit('Swap the item for something less spicy')}
                  className="px-3.5 py-1.5 rounded-full bg-white hover:bg-stone-100 border border-stone-200 text-stone-700 text-xs font-medium transition"
                >
                  Swap for less spicy
                </button>
                <button
                  onClick={() => submit('Make it two')}
                  className="px-3.5 py-1.5 rounded-full bg-white hover:bg-stone-100 border border-stone-200 text-stone-700 text-xs font-medium transition"
                >
                  Make it two
                </button>
              </>
            ) : (
              <>
                <button
                  onClick={() => submit('Preview my order')}
                  className="px-3.5 py-1.5 rounded-full bg-stone-900 hover:bg-stone-800 text-white text-xs font-semibold shadow-sm transition"
                >
                  Preview my order
                </button>
                <button
                  onClick={() => submit('Show me my cart')}
                  className="px-3.5 py-1.5 rounded-full bg-white hover:bg-stone-100 border border-stone-200 text-stone-700 text-xs font-medium transition"
                >
                  Show me my cart
                </button>
                <button
                  onClick={() => submit('Clear my cart')}
                  className="px-3.5 py-1.5 rounded-full bg-white hover:bg-stone-100 border border-stone-200 text-stone-700 text-xs font-medium transition"
                >
                  Clear my cart
                </button>
              </>
            )}
          </div>
        </div>
      )}

      {/* Composer */}
      <div className="p-4 border-t border-stone-200 bg-white">
        <div className="max-w-3xl mx-auto flex items-end gap-2">
          <textarea
            rows={1}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="Ask Genie… e.g. 'Spicy veg dinner under ₹300 in 30 mins, no peanuts'"
            disabled={streaming}
            className="flex-1 resize-none px-4 py-3 rounded-2xl border border-stone-200 bg-stone-50 focus:bg-white text-sm focus:outline-none focus:ring-2 focus:ring-orange-500/30 focus:border-orange-500 max-h-32"
          />
          <button
            onClick={() => submit()}
            disabled={!input.trim() || streaming}
            className="p-3 rounded-2xl bg-orange-600 hover:bg-orange-700 disabled:opacity-40 text-white transition shadow-sm shrink-0"
            title="Send message"
          >
            {streaming ? <Loader2 className="w-5 h-5 animate-spin" /> : <Send className="w-5 h-5" />}
          </button>
        </div>
      </div>
    </main>
  )
}
