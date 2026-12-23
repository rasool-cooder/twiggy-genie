import React from 'react'
import {
  Sparkles,
  Plus,
  MessageSquare,
  Trash2,
  User,
  LogOut,
  Package,
  MapPin,
  ShieldAlert,
} from 'lucide-react'

const DIET_BADGE = {
  veg: { label: 'Veg', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
  jain: { label: 'Jain', cls: 'bg-teal-50 text-teal-700 border-teal-200' },
  eggetarian: { label: 'Eggetarian', cls: 'bg-amber-50 text-amber-700 border-amber-200' },
  nonveg: { label: 'Non-Veg', cls: 'bg-rose-50 text-rose-700 border-rose-200' },
}

export default function Sidebar({
  user,
  conversations,
  activeConversationId,
  onNewChat,
  onSelectConversation,
  onDeleteConversation,
  onOpenProfile,
  onLogout,
  ordersCount,
  onOpenOrdersTab,
}) {
  const profile = user?.profile || {}
  const badge = DIET_BADGE[profile.diet] || DIET_BADGE.veg

  return (
    <aside className="w-64 shrink-0 bg-white border-r border-stone-200 flex flex-col h-full">
      {/* Brand header */}
      <div className="p-4 border-b border-stone-100">
        <div className="flex items-center gap-2.5">
          <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-orange-500 to-amber-500 flex items-center justify-center shadow-sm">
            <Sparkles className="w-5 h-5 text-white" />
          </div>
          <div>
            <div className="font-bold text-stone-900 leading-tight">Twiggy Genie</div>
            <div className="text-[11px] text-stone-500">AI Ordering · MCP</div>
          </div>
        </div>

        <button
          onClick={onNewChat}
          className="mt-4 w-full py-2.5 px-3 rounded-xl bg-orange-600 hover:bg-orange-700 text-white text-sm font-semibold flex items-center justify-center gap-2 transition shadow-sm"
        >
          <Plus className="w-4 h-4" />
          New Conversation
        </button>

        <button
          onClick={onOpenOrdersTab}
          className="mt-2 w-full py-2 px-3 rounded-xl bg-stone-50 hover:bg-stone-100 text-stone-700 text-xs font-medium flex items-center justify-between transition border border-stone-200/70"
        >
          <span className="flex items-center gap-2">
            <Package className="w-3.5 h-3.5 text-orange-600" />
            My Orders
          </span>
          {ordersCount > 0 && (
            <span className="px-1.5 py-0.5 rounded-full bg-orange-100 text-orange-700 text-[10px] font-bold">
              {ordersCount}
            </span>
          )}
        </button>
      </div>

      {/* Previous conversations */}
      <div className="flex-1 overflow-y-auto p-3">
        <div className="text-[11px] uppercase tracking-wider font-semibold text-stone-400 px-2 mb-2">
          Conversations
        </div>
        {conversations.length === 0 ? (
          <p className="text-xs text-stone-400 px-2 py-3">
            No conversations yet. Ask Genie what you're craving!
          </p>
        ) : (
          <div className="space-y-1">
            {conversations.map((conv) => {
              const active = conv.id === activeConversationId
              return (
                <div
                  key={conv.id}
                  className={`group flex items-center justify-between rounded-xl px-2.5 py-2 cursor-pointer transition ${
                    active
                      ? 'bg-orange-50 text-orange-900 border border-orange-200/70'
                      : 'text-stone-700 hover:bg-stone-100'
                  }`}
                  onClick={() => onSelectConversation(conv.id)}
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <MessageSquare className={`w-3.5 h-3.5 shrink-0 ${active ? 'text-orange-600' : 'text-stone-400'}`} />
                    <span className="text-xs font-medium truncate">{conv.title}</span>
                  </div>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation()
                      onDeleteConversation(conv.id)
                    }}
                    className="opacity-0 group-hover:opacity-100 p-1 rounded hover:bg-rose-100 text-stone-400 hover:text-rose-600 transition"
                    title="Delete conversation"
                  >
                    <Trash2 className="w-3 h-3" />
                  </button>
                </div>
              )
            })}
          </div>
        )}
      </div>

      {/* User profile card */}
      <div className="p-3 border-t border-stone-200 bg-stone-50/70">
        <button
          onClick={onOpenProfile}
          className="w-full text-left p-2.5 rounded-xl hover:bg-white border border-transparent hover:border-stone-200 transition"
        >
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-full bg-orange-100 text-orange-700 flex items-center justify-center font-bold text-xs shrink-0">
              <User className="w-4 h-4" />
            </div>
            <div className="min-w-0 flex-1">
              <div className="text-xs font-semibold text-stone-900 truncate">{user?.name}</div>
              <div className="flex items-center gap-1 text-[11px] text-stone-500">
                <MapPin className="w-3 h-3" />
                <span className="truncate">{profile.city || 'Bengaluru'}</span>
              </div>
            </div>
          </div>

          <div className="mt-2 flex flex-wrap gap-1">
            <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold border ${badge.cls}`}>
              {badge.label}
            </span>
            {profile.default_budget != null && (
              <span className="px-2 py-0.5 rounded-full text-[10px] font-medium bg-stone-100 text-stone-600 border border-stone-200">
                ≤ ₹{profile.default_budget}
              </span>
            )}
            {(profile.allergens || []).length > 0 && (
              <span className="px-2 py-0.5 rounded-full text-[10px] font-medium bg-rose-50 text-rose-700 border border-rose-200 flex items-center gap-0.5">
                <ShieldAlert className="w-2.5 h-2.5" />
                {profile.allergens.join(', ')}
              </span>
            )}
          </div>
        </button>

        <button
          onClick={onLogout}
          className="mt-1 w-full px-3 py-1.5 rounded-lg text-xs text-stone-500 hover:text-rose-600 hover:bg-rose-50 flex items-center gap-1.5 transition"
        >
          <LogOut className="w-3.5 h-3.5" />
          Sign out
        </button>
      </div>
    </aside>
  )
}
