import React from 'react'
import { CheckCircle2, Circle, Clock, XCircle, FastForward, Package } from 'lucide-react'

const STAGES = ['PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED']

const STATUS_STYLE = {
  PLACED: 'bg-blue-50 text-blue-700 border-blue-200',
  ACCEPTED: 'bg-indigo-50 text-indigo-700 border-indigo-200',
  PREPARING: 'bg-amber-50 text-amber-700 border-amber-200',
  OUT_FOR_DELIVERY: 'bg-orange-50 text-orange-700 border-orange-200',
  DELIVERED: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  CANCELLED: 'bg-rose-50 text-rose-700 border-rose-200',
}

export default function OrderTracker({ orders, onCancelOrder, onAdvanceOrder }) {
  if (!orders.length) {
    return (
      <div className="h-full flex flex-col items-center justify-center text-center px-4 py-12">
        <div className="w-14 h-14 rounded-2xl bg-stone-100 text-stone-400 flex items-center justify-center mb-3">
          <Package className="w-7 h-7" />
        </div>
        <p className="text-sm font-semibold text-stone-800">No orders yet</p>
        <p className="text-xs text-stone-500 mt-1">
          Confirmed orders will appear here with live SSE status updates.
        </p>
      </div>
    )
  }

  return (
    <div className="space-y-3">
      {orders.map((order) => {
        const isCancelled = order.status === 'CANCELLED'
        const isDelivered = order.status === 'DELIVERED'
        const canCancel = ['PLACED', 'ACCEPTED', 'PREPARING'].includes(order.status)
        const currentIdx = STAGES.indexOf(order.status)

        return (
          <div
            key={order.order_id}
            className="p-3.5 rounded-2xl border border-stone-200 bg-white shadow-sm space-y-3"
          >
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="font-bold text-xs text-stone-900 truncate">
                  {order.restaurant_name}
                </div>
                <div className="text-[10px] font-mono text-stone-400 mt-0.5 truncate">
                  {order.order_id}
                </div>
              </div>
              <span
                className={`px-2 py-0.5 rounded-full text-[10px] font-bold border shrink-0 ${
                  STATUS_STYLE[order.status] || STATUS_STYLE.PLACED
                }`}
              >
                {order.status.replace(/_/g, ' ')}
              </span>
            </div>

            {/* Items */}
            <div className="text-xs text-stone-600 space-y-0.5 border-t border-b border-stone-100 py-2">
              {order.items.map((it) => (
                <div key={it.dish_id} className="flex justify-between">
                  <span className="truncate">
                    {it.quantity}× {it.dish_name}
                  </span>
                  <span className="font-medium shrink-0 ml-2">₹{it.line_total.toFixed(0)}</span>
                </div>
              ))}
              <div className="flex justify-between font-bold text-stone-900 pt-1">
                <span>Total</span>
                <span>₹{order.total.toFixed(2)}</span>
              </div>
            </div>

            {/* Progress steps */}
            {isCancelled ? (
              <div className="flex items-center gap-1.5 text-xs text-rose-600">
                <XCircle className="w-4 h-4 shrink-0" />
                <span>Cancelled{order.cancel_reason ? `: ${order.cancel_reason}` : ''}</span>
              </div>
            ) : (
              <div className="space-y-1">
                {STAGES.map((stage, idx) => {
                  const done = idx <= currentIdx
                  return (
                    <div key={stage} className="flex items-center gap-2 text-[11px]">
                      {done ? (
                        <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
                      ) : (
                        <Circle className="w-3.5 h-3.5 text-stone-300 shrink-0" />
                      )}
                      <span className={done ? 'text-stone-800 font-medium' : 'text-stone-400'}>
                        {stage.replace(/_/g, ' ')}
                      </span>
                    </div>
                  )
                })}
                <div className="flex items-center gap-1 text-[11px] text-stone-500 pt-1">
                  <Clock className="w-3 h-3" />
                  ETA ~{order.eta_minutes} min · {order.delivery_address}
                </div>
              </div>
            )}

            {/* Action buttons */}
            {!isCancelled && !isDelivered && (
              <div className="flex gap-2 pt-1">
                <button
                  onClick={() => onAdvanceOrder(order.order_id)}
                  className="flex-1 py-1.5 px-2 rounded-lg bg-stone-100 hover:bg-stone-200 text-stone-700 text-[11px] font-medium flex items-center justify-center gap-1 transition"
                  title="Advance simulated status"
                >
                  <FastForward className="w-3 h-3" />
                  Next Stage
                </button>
                {canCancel && (
                  <button
                    onClick={() => onCancelOrder(order.order_id)}
                    className="flex-1 py-1.5 px-2 rounded-lg bg-rose-50 hover:bg-rose-100 text-rose-700 text-[11px] font-medium transition"
                  >
                    Cancel
                  </button>
                )}
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}
