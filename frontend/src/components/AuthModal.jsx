import React, { useState } from 'react'
import { Sparkles, ShieldCheck, ArrowRight } from 'lucide-react'
import { api } from '../api'

const CITIES = ['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Chennai', 'Pune']
const ALLERGEN_OPTIONS = ['peanut', 'tree_nut', 'dairy', 'gluten', 'soy', 'egg', 'shellfish']

export default function AuthModal({ onAuthenticated }) {
  const [mode, setMode] = useState('login')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [name, setName] = useState('')
  const [diet, setDiet] = useState('veg')
  const [city, setCity] = useState('Bengaluru')
  const [address, setAddress] = useState('Indiranagar 100ft Rd')
  const [budget, setBudget] = useState(500)
  const [allergens, setAllergens] = useState(['peanut'])

  const toggleAllergen = (item) => {
    setAllergens((prev) =>
      prev.includes(item) ? prev.filter((a) => a !== item) : [...prev, item]
    )
  }

  const handleSubmit = async (e) => {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      const data =
        mode === 'login'
          ? await api.login({ email, password })
          : await api.signup({
              email,
              password,
              name: name || 'Twiggy Foodie',
              diet,
              city,
              address,
              allergens,
              default_budget: Number(budget) || 500,
            })
      onAuthenticated(data.token, data.user)
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  const handleQuickDemo = async () => {
    setError('')
    setLoading(true)
    try {
      const { token } = await api.evalToken({
        diet,
        allergens,
        city,
        budget: Number(budget) || 500,
        address,
      })
      onAuthenticated(token, null)
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="min-h-screen bg-gradient-to-br from-orange-50 via-stone-50 to-amber-50 flex items-center justify-center p-4">
      <div className="w-full max-w-4xl grid md:grid-cols-2 bg-white rounded-3xl shadow-xl border border-stone-200/80 overflow-hidden">
        {/* Left brand showcase */}
        <div className="bg-gradient-to-br from-orange-600 to-amber-600 text-white p-8 md:p-10 flex flex-col justify-between">
          <div>
            <div className="flex items-center gap-2.5 mb-8">
              <div className="w-10 h-10 rounded-2xl bg-white/20 backdrop-blur flex items-center justify-center">
                <Sparkles className="w-5 h-5 text-white" />
              </div>
              <div>
                <h1 className="text-xl font-bold tracking-tight">Twiggy Genie</h1>
                <p className="text-xs text-orange-100">AI Food Ordering over MCP</p>
              </div>
            </div>

            <h2 className="text-3xl font-bold leading-tight mb-4">
              Cravings, understood safely.
            </h2>
            <p className="text-orange-100 text-sm leading-relaxed mb-8">
              Tell Genie what you want in plain English. Powered by Gemini function calling
              over our authenticated Streamable HTTP <code className="bg-white/15 px-1.5 py-0.5 rounded">/mcp</code> server.
            </p>

            <div className="space-y-3 text-sm">
              {[
                '120 restaurants & 3,000 dishes across 6 cities',
                'Backend-enforced diet, allergen & ₹2,000 guardrails',
                'Two-step confirmation ID ordering & live SSE tracking',
                'Prompt-injection defense for untrusted menu text',
              ].map((item) => (
                <div key={item} className="flex items-start gap-2.5">
                  <ShieldCheck className="w-4 h-4 mt-0.5 shrink-0 text-amber-200" />
                  <span className="text-orange-50">{item}</span>
                </div>
              ))}
            </div>
          </div>

          <p className="text-xs text-orange-200/90 mt-8">
            India AI Open · Round 2 · Twiggy Genie
          </p>
        </div>

        {/* Right auth form */}
        <div className="p-8 md:p-10">
          <div className="flex bg-stone-100 rounded-xl p-1 mb-6">
            <button
              type="button"
              onClick={() => { setMode('login'); setError('') }}
              className={`flex-1 py-2 text-sm font-medium rounded-lg transition ${
                mode === 'login' ? 'bg-white shadow text-stone-900' : 'text-stone-500 hover:text-stone-800'
              }`}
            >
              Sign In
            </button>
            <button
              type="button"
              onClick={() => { setMode('signup'); setError('') }}
              className={`flex-1 py-2 text-sm font-medium rounded-lg transition ${
                mode === 'signup' ? 'bg-white shadow text-stone-900' : 'text-stone-500 hover:text-stone-800'
              }`}
            >
              Create Account
            </button>
          </div>

          {error && (
            <div className="mb-4 p-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-sm">
              {error}
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-4">
            {mode === 'signup' && (
              <div>
                <label className="block text-xs font-medium text-stone-600 mb-1">Full Name</label>
                <input
                  type="text"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Priya Sharma"
                  required
                  className="w-full px-3.5 py-2.5 rounded-xl border border-stone-200 text-sm focus:outline-none focus:ring-2 focus:ring-orange-500/30 focus:border-orange-500"
                />
              </div>
            )}

            <div>
              <label className="block text-xs font-medium text-stone-600 mb-1">Email</label>
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                required
                className="w-full px-3.5 py-2.5 rounded-xl border border-stone-200 text-sm focus:outline-none focus:ring-2 focus:ring-orange-500/30 focus:border-orange-500"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-stone-600 mb-1">Password</label>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Minimum 6 characters"
                minLength={mode === 'signup' ? 6 : 1}
                required
                className="w-full px-3.5 py-2.5 rounded-xl border border-stone-200 text-sm focus:outline-none focus:ring-2 focus:ring-orange-500/30 focus:border-orange-500"
              />
            </div>

            {mode === 'signup' && (
              <>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="block text-xs font-medium text-stone-600 mb-1">Diet</label>
                    <select
                      value={diet}
                      onChange={(e) => setDiet(e.target.value)}
                      className="w-full px-3 py-2.5 rounded-xl border border-stone-200 text-sm bg-white focus:outline-none focus:ring-2 focus:ring-orange-500/30"
                    >
                      <option value="veg">Vegetarian</option>
                      <option value="jain">Jain</option>
                      <option value="eggetarian">Eggetarian</option>
                      <option value="nonveg">Non-Veg</option>
                    </select>
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-stone-600 mb-1">City</label>
                    <select
                      value={city}
                      onChange={(e) => setCity(e.target.value)}
                      className="w-full px-3 py-2.5 rounded-xl border border-stone-200 text-sm bg-white focus:outline-none focus:ring-2 focus:ring-orange-500/30"
                    >
                      {CITIES.map((c) => (
                        <option key={c} value={c}>{c}</option>
                      ))}
                    </select>
                  </div>
                </div>

                <div className="grid grid-cols-3 gap-3">
                  <div className="col-span-2">
                    <label className="block text-xs font-medium text-stone-600 mb-1">Address</label>
                    <input
                      type="text"
                      value={address}
                      onChange={(e) => setAddress(e.target.value)}
                      className="w-full px-3 py-2 rounded-xl border border-stone-200 text-sm"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-stone-600 mb-1">Budget (₹)</label>
                    <input
                      type="number"
                      min="0"
                      value={budget}
                      onChange={(e) => setBudget(e.target.value)}
                      className="w-full px-3 py-2 rounded-xl border border-stone-200 text-sm"
                    />
                  </div>
                </div>

                <div>
                  <label className="block text-xs font-medium text-stone-600 mb-1.5">Allergens to Avoid</label>
                  <div className="flex flex-wrap gap-1.5">
                    {ALLERGEN_OPTIONS.map((alg) => {
                      const active = allergens.includes(alg)
                      return (
                        <button
                          key={alg}
                          type="button"
                          onClick={() => toggleAllergen(alg)}
                          className={`px-2.5 py-1 rounded-full text-xs font-medium border transition ${
                            active
                              ? 'bg-rose-50 border-rose-300 text-rose-700'
                              : 'bg-stone-50 border-stone-200 text-stone-600 hover:bg-stone-100'
                          }`}
                        >
                          {alg.replace('_', ' ')}
                        </button>
                      )
                    })}
                  </div>
                </div>
              </>
            )}

            <button
              type="submit"
              disabled={loading}
              className="w-full py-2.5 px-4 bg-orange-600 hover:bg-orange-700 disabled:opacity-60 text-white font-semibold rounded-xl text-sm flex items-center justify-center gap-2 transition shadow-sm"
            >
              {loading ? 'Please wait…' : mode === 'login' ? 'Sign In' : 'Create Account'}
              <ArrowRight className="w-4 h-4" />
            </button>
          </form>

          <div className="mt-6 pt-5 border-t border-stone-200">
            <p className="text-xs text-stone-500 text-center mb-2.5">
              Evaluating? Spin up an instant isolated session via <code className="text-stone-700">/api/eval/token</code>
            </p>
            <button
              type="button"
              disabled={loading}
              onClick={handleQuickDemo}
              className="w-full py-2 px-4 bg-stone-100 hover:bg-stone-200 text-stone-800 font-medium rounded-xl text-xs transition"
            >
              Try Instant Demo ({diet}, {city}, avoid {allergens.join(', ') || 'none'})
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
