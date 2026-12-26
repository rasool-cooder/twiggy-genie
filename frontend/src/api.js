/**
 * API helper for Twiggy Genie REST and SSE endpoints.
 * Uses relative `/api` in dev (Vite proxy) or VITE_API_BASE_URL in production (Render).
 */
const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/+$/, '')

const TOKEN_KEY = 'twiggy_genie_token'

export function getStoredToken() {
  return localStorage.getItem(TOKEN_KEY) || ''
}

export function setStoredToken(token) {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token)
  } else {
    localStorage.removeItem(TOKEN_KEY)
  }
}

export function apiUrl(path) {
  return `${API_BASE}${path}`
}

async function request(path, options = {}) {
  const token = getStoredToken()
  const headers = {
    'Content-Type': 'application/json',
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(options.headers || {}),
  }

  const res = await fetch(apiUrl(path), {
    ...options,
    headers,
  })

  if (res.status === 204) return null

  let data = null
  try {
    data = await res.json()
  } catch {
    data = null
  }

  if (!res.ok) {
    const detail = data?.detail
    const message =
      typeof detail === 'string'
        ? detail
        : detail?.message || data?.error || `Request failed (${res.status})`
    const err = new Error(message)
    err.status = res.status
    err.code = detail?.code
    throw err
  }
  return data
}

export const api = {
  health: () => request('/health'),

  // Auth & Profile
  signup: (payload) => request('/api/auth/signup', { method: 'POST', body: JSON.stringify(payload) }),
  login: (payload) => request('/api/auth/login', { method: 'POST', body: JSON.stringify(payload) }),
  evalToken: (payload) => request('/api/eval/token', { method: 'POST', body: JSON.stringify(payload) }),
  me: () => request('/api/auth/me'),
  updateProfile: (payload) => request('/api/profile', { method: 'PUT', body: JSON.stringify(payload) }),

  // Catalog (optional quick browsing)
  searchRestaurants: (params = {}) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.append(k, String(v))
    })
    return request(`/api/restaurants?${qs.toString()}`)
  },
  getMenu: (restaurantId, params = {}) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.append(k, String(v))
    })
    return request(`/api/restaurants/${encodeURIComponent(restaurantId)}/menu?${qs.toString()}`)
  },

  // Cart
  getCart: (conversationId) =>
    request(
      conversationId
        ? `/api/cart?conversation_id=${encodeURIComponent(conversationId)}`
        : '/api/cart'
    ),
  addCartItem: (dishId, quantity = 1, conversationId) =>
    request(
      conversationId
        ? `/api/cart/items?conversation_id=${encodeURIComponent(conversationId)}`
        : '/api/cart/items',
      { method: 'POST', body: JSON.stringify({ dish_id: dishId, quantity }) }
    ),
  updateCartItem: (dishId, quantity, conversationId) =>
    request(
      conversationId
        ? `/api/cart/items/${encodeURIComponent(dishId)}?conversation_id=${encodeURIComponent(conversationId)}`
        : `/api/cart/items/${encodeURIComponent(dishId)}`,
      {
        method: 'PATCH',
        body: JSON.stringify({ quantity }),
      }
    ),
  removeCartItem: (dishId, conversationId) =>
    request(
      conversationId
        ? `/api/cart/items/${encodeURIComponent(dishId)}?conversation_id=${encodeURIComponent(conversationId)}`
        : `/api/cart/items/${encodeURIComponent(dishId)}`,
      { method: 'DELETE' }
    ),
  clearCart: (conversationId) =>
    request(
      conversationId
        ? `/api/cart?conversation_id=${encodeURIComponent(conversationId)}`
        : '/api/cart',
      { method: 'DELETE' }
    ),

  // Orders
  previewOrder: (conversationId) =>
    request(
      conversationId
        ? `/api/orders/preview?conversation_id=${encodeURIComponent(conversationId)}`
        : '/api/orders/preview',
      { method: 'POST' }
    ),
  placeOrder: (confirmationId, highValueConfirmed = false, conversationId) =>
    request(
      conversationId
        ? `/api/orders?conversation_id=${encodeURIComponent(conversationId)}`
        : '/api/orders',
      {
        method: 'POST',
        body: JSON.stringify({
          confirmation_id: confirmationId,
          high_value_confirmed: highValueConfirmed,
        }),
      }
    ),
  listOrders: () => request('/api/orders'),
  trackOrder: (orderId) => request(`/api/orders/${encodeURIComponent(orderId)}`),
  cancelOrder: (orderId, reason = 'Cancelled by user') =>
    request(`/api/orders/${encodeURIComponent(orderId)}/cancel`, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    }),
  advanceOrder: (orderId) =>
    request(`/api/orders/${encodeURIComponent(orderId)}/advance`, { method: 'POST' }),

  // Conversations
  listConversations: () => request('/api/chat/conversations'),
  createConversation: () => request('/api/chat/conversations', { method: 'POST' }),
  getConversation: (id) => request(`/api/chat/conversations/${encodeURIComponent(id)}`),
  deleteConversation: (id) =>
    request(`/api/chat/conversations/${encodeURIComponent(id)}`, { method: 'DELETE' }),
}

/**
 * Stream Genie chat turn over SSE (`POST /api/chat/stream`).
 * Invokes `onEvent(eventType, payload)` for each parsed SSE event.
 */
export async function streamChat(payload, onEvent, signal) {
  const token = getStoredToken()
  const res = await fetch(apiUrl('/api/chat/stream'), {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(payload),
    signal,
  })

  if (!res.ok || !res.body) {
    let msg = `Chat stream failed (${res.status})`
    try {
      const errData = await res.json()
      msg = errData?.detail || errData?.error || msg
    } catch {
      // ignore
    }
    throw new Error(msg)
  }

  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })

    let idx
    while ((idx = buffer.indexOf('\n\n')) !== -1) {
      const rawBlock = buffer.slice(0, idx)
      buffer = buffer.slice(idx + 2)

      let eventType = 'message'
      let dataLine = ''
      for (const line of rawBlock.split('\n')) {
        if (line.startsWith('event:')) eventType = line.slice(6).trim()
        else if (line.startsWith('data:')) dataLine += line.slice(5).trim()
      }
      if (dataLine) {
        try {
          onEvent(eventType, JSON.parse(dataLine))
        } catch {
          // ignore malformed chunk
        }
      }
    }
  }
}
