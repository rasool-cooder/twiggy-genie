import React, { useState } from 'react'
import { Wrench, ChevronDown, ChevronRight, CheckCircle2, AlertTriangle, Loader2 } from 'lucide-react'

export default function ToolTrace({ toolCalls = [] }) {
  const [expanded, setExpanded] = useState(false)
  const [openIdx, setOpenIdx] = useState(null)

  if (!toolCalls.length) return null

  const errorCount = toolCalls.filter((t) => t.is_error).length
  const running = toolCalls.some((t) => t.status === 'running')

  return (
    <div className="mb-2.5 rounded-xl border border-stone-200 bg-stone-50/90 overflow-hidden text-xs">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="w-full px-3 py-2 flex items-center justify-between hover:bg-stone-100/80 transition"
      >
        <div className="flex items-center gap-2 text-stone-700 font-medium">
          {running ? (
            <Loader2 className="w-3.5 h-3.5 text-orange-500 animate-spin" />
          ) : errorCount > 0 ? (
            <AlertTriangle className="w-3.5 h-3.5 text-amber-600" />
          ) : (
            <Wrench className="w-3.5 h-3.5 text-orange-600" />
          )}
          <span>
            {toolCalls.length} MCP tool call{toolCalls.length > 1 ? 's' : ''}
            {errorCount > 0 ? ` (${errorCount} blocked/error)` : ''}
          </span>
        </div>
        <div className="flex items-center gap-1 text-stone-400">
          <span className="hidden sm:inline font-mono text-[11px]">
            {toolCalls.map((t) => t.name).join(' → ')}
          </span>
          {expanded ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
        </div>
      </button>

      {expanded && (
        <div className="border-t border-stone-200 divide-y divide-stone-200/80 bg-white">
          {toolCalls.map((tc, idx) => (
            <div key={`${tc.name}-${idx}`} className="p-2.5">
              <button
                type="button"
                onClick={() => setOpenIdx(openIdx === idx ? null : idx)}
                className="w-full flex items-center justify-between text-left gap-2"
              >
                <div className="flex items-center gap-1.5 min-w-0">
                  {tc.status === 'running' ? (
                    <Loader2 className="w-3.5 h-3.5 text-orange-500 animate-spin shrink-0" />
                  ) : tc.is_error ? (
                    <AlertTriangle className="w-3.5 h-3.5 text-rose-500 shrink-0" />
                  ) : (
                    <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
                  )}
                  <span className="font-mono font-semibold text-stone-800">{tc.name}</span>
                  <span className="text-stone-400 truncate font-mono text-[11px]">
                    ({Object.entries(tc.args || {}).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(', ')})
                  </span>
                </div>
                {tc.duration_ms !== undefined && (
                  <span className="text-[11px] text-stone-400 shrink-0">{tc.duration_ms}ms</span>
                )}
              </button>

              {openIdx === idx && (
                <div className="mt-2 space-y-1.5">
                  <div>
                    <div className="text-[10px] uppercase tracking-wider text-stone-400 font-semibold">Arguments</div>
                    <pre className="mt-0.5 p-2 rounded-lg bg-stone-50 border border-stone-200 overflow-x-auto text-[11px] text-stone-700 max-h-32">
                      {JSON.stringify(tc.args || {}, null, 2)}
                    </pre>
                  </div>
                  {tc.result !== undefined && (
                    <div>
                      <div className="text-[10px] uppercase tracking-wider text-stone-400 font-semibold">MCP Response</div>
                      <pre className="mt-0.5 p-2 rounded-lg bg-stone-50 border border-stone-200 overflow-x-auto text-[11px] text-stone-700 max-h-48">
                        {JSON.stringify(tc.result, null, 2)}
                      </pre>
                    </div>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
