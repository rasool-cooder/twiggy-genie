import React, { useEffect, useState } from 'react'
import {
  ShoppingBag,
  Clock,
  MapPin,
  Minus,
  Plus,
  Trash2,
  ShieldCheck,
  AlertTriangle,
  CheckCircle2,
  Flame,
  Package,
} from 'lucide-react'
import OrderTracker from './OrderTracker'

const VEG_DOT = {
  veg: 'border-emerald-600 bg-emerald-600',
  egg: 'border-amber-500 bg-amber-500',
  nonveg: 'border-rose-600 bg-rose-600',
}

export default function CartPanel({
  cart,
  orders,
  activeTab,
  onTabChange,
  onUpdateQty,
  onRemoveItem,
  onClearCart,
  onPreviewOrder,
  onPlaceOrder,
  onCancelOrder,
  onAdvanceOrder,
  preview,
  actionLoading,
  panelError,
}) {
  const items = cart?.items || []
  const isEmpty = items.length === 0
  const isBlocked = Boolean(cart?.order_blocked)
  const blockingReasons = cart?.blocking_reasons || []
  const itemSignature = items
    .map((it) => `${it.dish_id}:${it.quantity}:${Number(it.unit_price).toFixed(2)}`)
    .sort()
    .join('|')

  const rawConfId = preview?.confirmation_id || cart?.active_confirmation_id || null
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
  const activeConfirmationId = isBlocked || previewMismatch || isExpired ? null : rawConfId
  const requiresHighValue = Boolean(preview?.requires_high_value_confirm || cart?.requires_high_value_confirm)
  const payableTotal = Number(preview && !previewMismatch ? preview.total : cart?.total || 0)

  const [highValueChecked, setHighValueChecked] = useState(false)

  // Always reset explicit high-value consent whenever confirmation, cart version, dish, quantity, or total changes.
  useEffect(() => {
    setHighValueChecked(false)
  }, [activeConfirmationId, cart?.version, itemSignature, payableTotal.toFixed(2)])

  return (
    <aside className="w-80 xl:w-96 shrink-0 bg-white border-l border-stone-200 flex flex-col h-full">
      {/* Tabs */}
      <div className="p-3 border-b border-stone-200 flex gap-1.5 bg-stone-50/70">
        <button
          onClick={() => onTabChange('cart')}
          className={`flex-1 py-2 px-3 rounded-xl text-xs font-semibold flex items-center justify-center gap-1.5 transition ${
            activeTab === 'cart'
              ? 'bg-white text-stone-900 shadow-sm border border-stone-200'
              : 'text-stone-500 hover:text-stone-800'
          }`}
        >
          <ShoppingBag className="w-3.5 h-3.5 text-orange-600" />
          Cart ({cart?.item_count || 0})
        </button>
        <button
          onClick={() => onTabChange('orders')}
          className={`flex-1 py-2 px-3 rounded-xl text-xs font-semibold flex items-center justify-center gap-1.5 transition ${
            activeTab === 'orders'
              ? 'bg-white text-stone-900 shadow-sm border border-stone-200'
              : 'text-stone-500 hover:text-stone-800'
          }`}
        >
          <Package className="w-3.5 h-3.5 text-orange-600" />
          Orders ({orders.length})
        </button>
      </div>

      {activeTab === 'orders' ? (
        <div className="flex-1 overflow-y-auto p-4">
          <OrderTracker
            orders={orders}
            onCancelOrder={onCancelOrder}
            onAdvanceOrder={onAdvanceOrder}
          />
        </div>
      ) : (
        <>
          <div className="flex-1 overflow-y-auto p-4">
            {panelError && (
              <div className="mb-3 p-2.5 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-xs">
                {panelError}
              </div>
            )}

            {isEmpty ? (
              <div className="h-full flex flex-col items-center justify-center text-center px-6 py-12">
                <div className="w-14 h-14 rounded-2xl bg-orange-50 text-orange-500 flex items-center justify-center mb-3">
                  <ShoppingBag className="w-7 h-7" />
                </div>
                <p className="text-sm font-semibold text-stone-800">Your cart is empty</p>
                <p className="text-xs text-stone-500 mt-1 leading-relaxed">
                  Ask Genie to find dishes matching your diet, spice level, budget, and delivery time.
                </p>
              </div>
            ) : (
              <div>
                {/* Restaurant Header */}
                <div className="pb-3 mb-3 border-b border-stone-100 flex items-start justify-between gap-2">
                  <div>
                    <h3 className="font-bold text-stone-900 text-sm">{cart.restaurant_name}</h3>
                    <div className="flex flex-wrap items-center gap-2 mt-1 text-[11px] text-stone-500">
                      <span
                        className={`px-1.5 py-0.5 rounded font-semibold ${
                          cart.restaurant_is_open
                            ? 'bg-emerald-50 text-emerald-700'
                            : 'bg-rose-50 text-rose-700'
                        }`}
                      >
                        {cart.restaurant_is_open ? 'OPEN' : 'CLOSED'}
                      </span>
                      {cart.estimated_eta_minutes != null && (
                        <span className="flex items-center gap-0.5">
                          <Clock className="w-3 h-3" />
                          ~{cart.estimated_eta_minutes} min
                        </span>
                      )}
                      {cart.distance_km != null && (
                        <span className="flex items-center gap-0.5">
                          <MapPin className="w-3 h-3" />
                          {cart.distance_km} km
                        </span>
                      )}
                    </div>
                  </div>
                  <button
                    onClick={onClearCart}
                    disabled={actionLoading}
                    className="p-1.5 rounded-lg text-stone-400 hover:text-rose-600 hover:bg-rose-50 transition"
                    title="Clear cart"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>

                {/* Items */}
                <div className="space-y-3">
                  {items.map((item) => (
                    <div
                      key={item.dish_id}
                      className="p-3 rounded-xl bg-stone-50 border border-stone-200/70"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <span
                              className={`w-2.5 h-2.5 rounded-full shrink-0 ${
                                (VEG_DOT[item.veg_type] || VEG_DOT.veg).split(' ')[1]
                              }`}
                            />
                            <span className="text-xs font-semibold text-stone-900 truncate">
                              {item.dish_name}
                            </span>
                          </div>
                          <div className="flex flex-wrap items-center gap-1.5 mt-1 text-[10px] text-stone-500">
                            {item.jain_friendly && (
                              <span className="px-1.5 py-0.5 rounded bg-teal-50 text-teal-700 font-medium">
                                Jain
                              </span>
                            )}
                            {item.spice_level > 0 && (
                              <span className="flex items-center gap-0.5 text-orange-600">
                                <Flame className="w-2.5 h-2.5" />
                                Spice {item.spice_level}/5
                              </span>
                            )}
                            <span>₹{item.unit_price} each</span>
                          </div>
                        </div>
                        <span className="text-xs font-bold text-stone-900 shrink-0">
                          ₹{item.line_total.toFixed(2)}
                        </span>
                      </div>

                      <div className="mt-2.5 flex items-center justify-between">
                        <div className="flex items-center gap-1 bg-white border border-stone-200 rounded-lg p-0.5">
                          <button
                            onClick={() =>
                              item.quantity <= 1
                                ? onRemoveItem(item.dish_id)
                                : onUpdateQty(item.dish_id, item.quantity - 1)
                            }
                            disabled={actionLoading}
                            className="p-1 rounded hover:bg-stone-100 text-stone-600"
                          >
                            <Minus className="w-3 h-3" />
                          </button>
                          <span className="px-2 text-xs font-semibold text-stone-900">
                            {item.quantity}
                          </span>
                          <button
                            onClick={() => onUpdateQty(item.dish_id, item.quantity + 1)}
                            disabled={actionLoading}
                            className="p-1 rounded hover:bg-stone-100 text-stone-600"
                          >
                            <Plus className="w-3 h-3" />
                          </button>
                        </div>
                        <button
                          onClick={() => onRemoveItem(item.dish_id)}
                          disabled={actionLoading}
                          className="text-[11px] text-stone-400 hover:text-rose-600 transition"
                        >
                          Remove
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Bill Summary & 2-step Confirmation Footer */}
          {!isEmpty && (
            <div className="p-4 border-t border-stone-200 bg-stone-50/70 space-y-3">
              <div className="space-y-1.5 text-xs">
                <div className="flex justify-between text-stone-600">
                  <span>Subtotal</span>
                  <span>₹{cart.subtotal.toFixed(2)}</span>
                </div>
                <div className="flex justify-between text-stone-600">
                  <span>Delivery {cart.delivery_fee === 0 ? '(FREE ≥ ₹499)' : ''}</span>
                  <span>{cart.delivery_fee === 0 ? 'FREE' : `₹${cart.delivery_fee.toFixed(2)}`}</span>
                </div>
                <div className="flex justify-between text-stone-600">
                  <span>Tax (5%)</span>
                  <span>₹{cart.tax.toFixed(2)}</span>
                </div>
                <div className="flex justify-between text-sm font-bold text-stone-900 pt-1.5 border-t border-stone-200">
                  <span>Total</span>
                  <span>₹{cart.total.toFixed(2)}</span>
                </div>
              </div>

              {/* Incompatible cart blocker (diet/allergen/closed) */}
              {isBlocked && (
                <div className="p-2.5 rounded-xl bg-rose-50 border border-rose-200 text-rose-800 text-[11px] space-y-1">
                  <div className="flex items-center gap-1.5 font-semibold">
                    <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                    Order blocked — cart conflict
                  </div>
                  {blockingReasons.map((reason, idx) => (
                    <p key={idx} className="leading-snug">{reason}</p>
                  ))}
                </div>
              )}

              {/* Confirmation status pill */}
              {activeConfirmationId ? (
                <div className="p-2.5 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-[11px]">
                  <div className="flex items-center gap-1.5 font-semibold">
                    <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                    Preview confirmed & locked
                  </div>
                  <div className="font-mono text-[10px] text-emerald-700 mt-0.5 truncate">
                    ID: {activeConfirmationId}
                  </div>
                </div>
              ) : (
                <div className="p-2 rounded-xl bg-white border border-stone-200 text-stone-500 text-[11px] flex items-center gap-1.5">
                  <ShieldCheck className="w-3.5 h-3.5 text-orange-500 shrink-0" />
                  Two-step verification required before placing order.
                </div>
              )}

              {requiresHighValue && (
                <div className="p-2.5 rounded-xl bg-amber-50 border border-amber-300 text-amber-900 text-[11px] space-y-1.5">
                  <div className="flex items-center gap-1.5 font-semibold">
                    <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                    High-value order (&gt; ₹2,000)
                  </div>
                  <label className="flex items-start gap-2 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={highValueChecked}
                      disabled={!activeConfirmationId || isBlocked || isExpired || previewMismatch}
                      onChange={(e) => setHighValueChecked(e.target.checked)}
                      className="mt-0.5 accent-amber-600"
                    />
                    <span>I explicitly confirm placing this ₹{payableTotal.toFixed(2)} order.</span>
                  </label>
                </div>
              )}

              {!activeConfirmationId ? (
                <button
                  onClick={onPreviewOrder}
                  disabled={actionLoading || !cart.restaurant_is_open || isBlocked}
                  className="w-full py-2.5 rounded-xl bg-stone-900 hover:bg-stone-800 disabled:opacity-50 text-white text-xs font-semibold transition"
                >
                  {actionLoading ? 'Validating…' : 'Preview & Lock Order'}
                </button>
              ) : (
                <button
                  onClick={() => onPlaceOrder(activeConfirmationId, highValueChecked)}
                  disabled={
                    actionLoading ||
                    isBlocked ||
                    isExpired ||
                    previewMismatch ||
                    (requiresHighValue && !highValueChecked)
                  }
                  className="w-full py-2.5 rounded-xl bg-orange-600 hover:bg-orange-700 disabled:opacity-50 text-white text-xs font-semibold transition shadow-sm"
                >
                  {actionLoading ? 'Placing Order…' : `Confirm & Place Order (₹${payableTotal.toFixed(2)})`}
                </button>
              )}
            </div>
          )}
        </>
      )}
    </aside>
  )
}
