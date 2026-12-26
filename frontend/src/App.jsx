import React, { useCallback, useEffect, useRef, useState } from 'react'
import { Menu, ShoppingBag, X } from 'lucide-react'
import { api, apiUrl, getStoredToken, setStoredToken, streamChat } from './api'
import AuthModal from './components/AuthModal'
import Sidebar from './components/Sidebar'
import ChatPanel from './components/ChatPanel'
import CartPanel from './components/CartPanel'
import ProfileModal from './components/ProfileModal'

export default function App() {
  const [token, setToken] = useState(getStoredToken())
  const [user, setUser] = useState(null)
  const [booting, setBooting] = useState(Boolean(getStoredToken()))
  const [geminiConfigured, setGeminiConfigured] = useState(true)

  const [conversations, setConversations] = useState([])
  const [activeConversationId, setActiveConversationId] = useState(null)
  const [messages, setMessages] = useState([])
  const [streaming, setStreaming] = useState(false)
  const [chatError, setChatError] = useState('')

  const [cart, setCart] = useState(null)
  const [preview, setPreview] = useState(null)
  const [orders, setOrders] = useState([])
  const [rightTab, setRightTab] = useState('cart')
  const [cartLoading, setCartLoading] = useState(false)
  const [cartError, setCartError] = useState('')

  const [showProfile, setShowProfile] = useState(false)
  const [mobileNav, setMobileNav] = useState(false)
  const [mobileCart, setMobileCart] = useState(false)

  const sseRef = useRef(null)

  const loadWorkspace = useCallback(async () => {
    try {
      const [meData, convData, cartData, orderData, healthData] = await Promise.all([
        api.me(),
        api.listConversations(),
        api.getCart(),
        api.listOrders(),
        api.health().catch(() => ({ gemini_configured: true })),
      ])
      setUser(meData)
      setConversations(convData)
      setCart(cartData)
      setOrders(orderData)
      setGeminiConfigured(Boolean(healthData?.gemini_configured))
    } catch (err) {
      if (err.status === 401) {
        setStoredToken('')
        setToken('')
        setUser(null)
      }
    } finally {
      setBooting(false)
    }
  }, [])

  useEffect(() => {
    if (token) {
      setBooting(true)
      loadWorkspace()
    } else {
      setBooting(false)
    }
  }, [token, loadWorkspace])

  // Subscribe to SSE live tracking for the most recent active order
  useEffect(() => {
    if (sseRef.current) {
      sseRef.current.close()
      sseRef.current = null
    }
    if (!token || !orders.length) return
    const activeOrder = orders.find(
      (o) => o.status !== 'DELIVERED' && o.status !== 'CANCELLED'
    )
    if (!activeOrder) return

    const es = new EventSource(
      apiUrl(`/api/orders/${encodeURIComponent(activeOrder.order_id)}/stream?token=${encodeURIComponent(token)}`)
    )
    es.addEventListener('status', (evt) => {
      try {
        const updated = JSON.parse(evt.data)
        setOrders((prev) =>
          prev.map((o) => (o.order_id === updated.order_id ? updated : o))
        )
        if (updated.status === 'DELIVERED' || updated.status === 'CANCELLED') {
          es.close()
        }
      } catch {
        // ignore parse error
      }
    })
    es.onerror = () => {
      es.close()
    }
    sseRef.current = es
    return () => {
      es.close()
    }
  }, [token, orders.map((o) => `${o.order_id}:${o.status}`).join('|')])

  const handleAuthenticated = (newToken, newUser) => {
    setStoredToken(newToken)
    setToken(newToken)
    if (newUser) setUser(newUser)
    setMessages([])
    setActiveConversationId(null)
    setPreview(null)
    setChatError('')
  }

  const handleLogout = () => {
    if (sseRef.current) sseRef.current.close()
    setStoredToken('')
    setToken('')
    setUser(null)
    setConversations([])
    setMessages([])
    setActiveConversationId(null)
    setCart(null)
    setPreview(null)
    setOrders([])
  }

  const handleNewChat = () => {
    setActiveConversationId(null)
    setMessages([])
    setChatError('')
    setMobileNav(false)
  }

  const handleSelectConversation = async (convId) => {
    setChatError('')
    setActiveConversationId(convId)
    setMobileNav(false)
    try {
      const [detail, c] = await Promise.all([
        api.getConversation(convId),
        api.getCart(convId),
      ])
      setMessages(detail.messages || [])
      setCart(c)
      if (!c?.active_confirmation_id) setPreview(null)
    } catch (err) {
      setChatError(err.message)
    }
  }

  const handleDeleteConversation = async (convId) => {
    try {
      await api.deleteConversation(convId)
      setConversations((prev) => prev.filter((c) => c.id !== convId))
      if (activeConversationId === convId) {
        setActiveConversationId(null)
        setMessages([])
      }
    } catch (err) {
      setChatError(err.message)
    }
  }

  const handleSendMessage = async (text, highValueConfirmed = false) => {
    setChatError('')
    setStreaming(true)

    const tempUserId = `u_${Date.now()}`
    const tempAssistantId = `a_${Date.now()}`
    setMessages((prev) => [
      ...prev,
      { id: tempUserId, role: 'user', content: text },
      { id: tempAssistantId, role: 'assistant', content: '', tool_calls: [] },
    ])

    let resolvedConvId = activeConversationId
    try {
      await streamChat(
        {
          conversation_id: activeConversationId,
          message: text,
          high_value_confirmed: highValueConfirmed,
        },
        (eventType, data) => {
          if (eventType === 'conversation') {
            resolvedConvId = data.conversation_id
            setActiveConversationId(data.conversation_id)
            setConversations((prev) => {
              const exists = prev.some((c) => c.id === data.conversation_id)
              if (exists) return prev
              return [
                {
                  id: data.conversation_id,
                  title: data.title,
                  created_at: new Date().toISOString(),
                  updated_at: new Date().toISOString(),
                },
                ...prev,
              ]
            })
          } else if (eventType === 'token') {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAssistantId
                  ? { ...m, content: (m.content ? `${m.content}\n\n` : '') + data.text }
                  : m
              )
            )
          } else if (eventType === 'tool_call') {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAssistantId
                  ? { ...m, tool_calls: [...(m.tool_calls || []), data] }
                  : m
              )
            )
          } else if (eventType === 'tool_result') {
            setMessages((prev) =>
              prev.map((m) => {
                if (m.id !== tempAssistantId) return m
                const updated = [...(m.tool_calls || [])]
                const idx = updated.findIndex(
                  (t) => t.name === data.name && t.status === 'running'
                )
                if (idx !== -1) updated[idx] = data
                else updated.push(data)
                return { ...m, tool_calls: updated }
              })
            )
            if (data.name === 'preview_order' && !data.is_error && data.result?.confirmation_id) {
              setPreview(data.result)
              setCartError('')
            }
            if (data.name === 'place_order' && data.is_error) {
              const errStr = JSON.stringify(data.result || '')
              if (/INVALIDATED|EXPIRED|STALE_CONFIRMATION|MISMATCH|BUDGET_APPROVAL/.test(errStr)) {
                setPreview(null)
              }
            }
            if (data.name === 'place_order' && !data.is_error) {
              setPreview(null)
              setCartError('')
              setRightTab('orders')
              api.listOrders().then(setOrders).catch(() => {})
            }
          } else if (eventType === 'cart') {
            setCart(data.cart)
            if (!data.cart?.active_confirmation_id || data.cart?.order_blocked) {
              setPreview(null)
            } else {
              setPreview((prev) => {
                if (prev && prev.confirmation_id === data.cart.active_confirmation_id) {
                  setCartError('')
                  return prev
                }
                return prev
              })
            }
          } else if (eventType === 'error') {
            setChatError(data.message)
          }
        }
      )
      // Sync cart/orders cleanly after turn completes
      const [c, o] = await Promise.all([api.getCart(resolvedConvId), api.listOrders()])
      setCart(c)
      setOrders(o)
      if (!c?.active_confirmation_id || c?.order_blocked) {
        setPreview(null)
      } else {
        setPreview((prev) => (prev && prev.confirmation_id !== c.active_confirmation_id ? null : prev))
      }
    } catch (err) {
      setChatError(err.message)
      setMessages((prev) => prev.filter((m) => !(m.id === tempAssistantId && !m.content && !(m.tool_calls || []).length)))
    } finally {
      setStreaming(false)
    }
  }

  // Direct cart & 2-step order controls (same backend API + confirmation ID security)
  const handleUpdateQty = async (dishId, qty) => {
    setCartLoading(true)
    setCartError('')
    try {
      const updated = await api.updateCartItem(dishId, qty, activeConversationId)
      setCart(updated)
      setPreview(null)
    } catch (err) {
      setCartError(err.message)
    } finally {
      setCartLoading(false)
    }
  }

  const handleRemoveItem = async (dishId) => {
    setCartLoading(true)
    setCartError('')
    try {
      const updated = await api.removeCartItem(dishId, activeConversationId)
      setCart(updated)
      setPreview(null)
    } catch (err) {
      setCartError(err.message)
    } finally {
      setCartLoading(false)
    }
  }

  const handleClearCart = async () => {
    setCartLoading(true)
    setCartError('')
    try {
      const updated = await api.clearCart(activeConversationId)
      setCart(updated)
      setPreview(null)
    } catch (err) {
      setCartError(err.message)
    } finally {
      setCartLoading(false)
    }
  }

  const handlePreviewOrder = async () => {
    setCartLoading(true)
    setCartError('')
    try {
      const prev = await api.previewOrder(activeConversationId)
      setPreview(prev)
      const c = await api.getCart(activeConversationId)
      setCart(c)
    } catch (err) {
      setCartError(err.message)
    } finally {
      setCartLoading(false)
    }
  }

  const handlePlaceOrder = async (confirmationId, highValueConfirmed) => {
    setCartLoading(true)
    setCartError('')
    try {
      const ord = await api.placeOrder(confirmationId, highValueConfirmed, activeConversationId)
      setPreview(null)
      const [c, o] = await Promise.all([api.getCart(activeConversationId), api.listOrders()])
      setCart(c)
      setOrders(o)
      setRightTab('orders')
      setMessages((prev) => [
        ...prev,
        {
          id: `sys_${Date.now()}`,
          role: 'assistant',
          content: `**Order placed!** Your order \`${ord.order_id}\` from **${ord.restaurant_name}** (₹${ord.total.toFixed(2)}, ETA ~${ord.eta_minutes} min) is now **${ord.status}**. Live tracking updates appear in the Orders tab.`,
          tool_calls: [],
        },
      ])
    } catch (err) {
      setCartError(err.message)
      // Clear stale confirmation state and resync cart on invalid/stale/mismatched errors.
      if (
        err.code &&
        /INVALIDATED|EXPIRED|STALE_CONFIRMATION|MISMATCH|BUDGET_APPROVAL|DIET_VIOLATION|ALLERGEN_/.test(
          err.code
        )
      ) {
        setPreview(null)
        api.getCart(activeConversationId).then(setCart).catch(() => {})
      }
    } finally {
      setCartLoading(false)
    }
  }

  const handleCancelOrder = async (orderId) => {
    try {
      const updated = await api.cancelOrder(orderId)
      setOrders((prev) => prev.map((o) => (o.order_id === updated.order_id ? updated : o)))
    } catch (err) {
      setCartError(err.message)
    }
  }

  const handleAdvanceOrder = async (orderId) => {
    try {
      const updated = await api.advanceOrder(orderId)
      setOrders((prev) => prev.map((o) => (o.order_id === updated.order_id ? updated : o)))
    } catch (err) {
      setCartError(err.message)
    }
  }

  if (booting) {
    return (
      <div className="h-screen flex items-center justify-center bg-stone-50 text-stone-500 text-sm">
        Loading Twiggy Genie…
      </div>
    )
  }

  if (!token || !user) {
    return <AuthModal onAuthenticated={handleAuthenticated} />
  }

  return (
    <div className="h-screen flex flex-col md:flex-row overflow-hidden bg-stone-50">
      {/* Mobile top bar */}
      <div className="md:hidden h-12 px-3 bg-white border-b border-stone-200 flex items-center justify-between shrink-0">
        <button onClick={() => setMobileNav(true)} className="p-2 rounded-lg hover:bg-stone-100">
          <Menu className="w-5 h-5" />
        </button>
        <span className="font-bold text-sm text-stone-900">Twiggy Genie</span>
        <button
          onClick={() => setMobileCart(true)}
          className="relative p-2 rounded-lg hover:bg-stone-100"
        >
          <ShoppingBag className="w-5 h-5 text-orange-600" />
          {(cart?.item_count || 0) > 0 && (
            <span className="absolute -top-0.5 -right-0.5 w-4 h-4 rounded-full bg-orange-600 text-white text-[10px] font-bold flex items-center justify-center">
              {cart.item_count}
            </span>
          )}
        </button>
      </div>

      {/* Left Sidebar (Desktop) */}
      <div className="hidden md:flex h-full">
        <Sidebar
          user={user}
          conversations={conversations}
          activeConversationId={activeConversationId}
          onNewChat={handleNewChat}
          onSelectConversation={handleSelectConversation}
          onDeleteConversation={handleDeleteConversation}
          onOpenProfile={() => setShowProfile(true)}
          onLogout={handleLogout}
          ordersCount={orders.length}
          onOpenOrdersTab={() => setRightTab('orders')}
        />
      </div>

      {/* Mobile Left Drawer */}
      {mobileNav && (
        <div className="fixed inset-0 z-40 md:hidden flex">
          <div className="relative h-full">
            <Sidebar
              user={user}
              conversations={conversations}
              activeConversationId={activeConversationId}
              onNewChat={handleNewChat}
              onSelectConversation={handleSelectConversation}
              onDeleteConversation={handleDeleteConversation}
              onOpenProfile={() => { setMobileNav(false); setShowProfile(true) }}
              onLogout={handleLogout}
              ordersCount={orders.length}
              onOpenOrdersTab={() => { setMobileNav(false); setRightTab('orders'); setMobileCart(true) }}
            />
            <button
              onClick={() => setMobileNav(false)}
              className="absolute top-3 right-3 p-1 rounded-lg bg-stone-100"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
          <div className="flex-1 bg-stone-900/30" onClick={() => setMobileNav(false)} />
        </div>
      )}

      {/* Center Chat */}
      <ChatPanel
        user={user}
        messages={messages}
        streaming={streaming}
        chatError={chatError}
        geminiConfigured={geminiConfigured}
        onSendMessage={handleSendMessage}
        cart={cart}
        preview={preview}
      />

      {/* Right Cart Panel (Desktop) */}
      <div className="hidden lg:flex h-full">
        <CartPanel
          cart={cart}
          orders={orders}
          activeTab={rightTab}
          onTabChange={setRightTab}
          onUpdateQty={handleUpdateQty}
          onRemoveItem={handleRemoveItem}
          onClearCart={handleClearCart}
          onPreviewOrder={handlePreviewOrder}
          onPlaceOrder={handlePlaceOrder}
          onCancelOrder={handleCancelOrder}
          onAdvanceOrder={handleAdvanceOrder}
          preview={preview}
          actionLoading={cartLoading}
          panelError={cartError}
        />
      </div>

      {/* Mobile Cart Drawer */}
      {mobileCart && (
        <div className="fixed inset-0 z-40 lg:hidden flex justify-end">
          <div className="flex-1 bg-stone-900/30" onClick={() => setMobileCart(false)} />
          <div className="relative h-full bg-white">
            <CartPanel
              cart={cart}
              orders={orders}
              activeTab={rightTab}
              onTabChange={setRightTab}
              onUpdateQty={handleUpdateQty}
              onRemoveItem={handleRemoveItem}
              onClearCart={handleClearCart}
              onPreviewOrder={handlePreviewOrder}
              onPlaceOrder={handlePlaceOrder}
              onCancelOrder={handleCancelOrder}
              onAdvanceOrder={handleAdvanceOrder}
              preview={preview}
              actionLoading={cartLoading}
              panelError={cartError}
            />
            <button
              onClick={() => setMobileCart(false)}
              className="absolute top-3 left-2 p-1 rounded-lg bg-stone-100"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>
      )}

      {showProfile && (
        <ProfileModal
          user={user}
          onClose={() => setShowProfile(false)}
          onSaved={(updatedProfile) => {
            setUser((prev) => ({ ...prev, profile: updatedProfile }))
            setPreview(null)
          }}
        />
      )}
    </div>
  )
}
