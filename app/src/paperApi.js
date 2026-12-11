import { useEffect, useRef, useState } from 'react'

export const QUOTE_INTERVAL = 5000
const EXPIRE_AFTER = 12000
const MAX_KEYS = 25

async function getJson(url, options = {}) {
  const response = await fetch(url, { ...options, headers: { Accept: 'application/json', ...options.headers }, cache: 'no-store' })
  const data = await response.json()
  if (!response.ok) {
    const error = new Error(typeof data.detail === 'string' ? data.detail : 'The request could not be completed.')
    error.status = response.status
    throw error
  }
  return data
}

export function useLiveOptionQuotes(instrumentKeys) {
  const fingerprint = [...new Set(instrumentKeys)].filter(Boolean).sort().join(',')
  const [state, setState] = useState(null)
  useEffect(() => {
    if (!fingerprint) return
    const keys = fingerprint.split(',')
    const groups = Array.from({length: Math.ceil(keys.length / MAX_KEYS)}, (_, i) => keys.slice(i * MAX_KEYS, (i + 1) * MAX_KEYS))
    let active = true, request, expireTimer
    const run = async () => {
      if (document.visibilityState !== 'visible' || request) return
      const controller = new AbortController()
      request = controller
      const timeout = window.setTimeout(() => controller.abort(), 4500)
      try {
        const payloads = await Promise.allSettled(groups.map((group) => getJson(
          '/api/market/option-quotes?' + new URLSearchParams({ instrument_keys: group.join(',') }),
          { signal: controller.signal },
        )))
        if (!active || request !== controller || document.visibilityState !== 'visible') return
        const responses = payloads.flatMap((result) => result.status === 'fulfilled' ? [result.value] : [])
        const quotes = Object.fromEntries(responses.flatMap((batch) =>
          batch.status === 'ok' && batch.session_status === 'open' ? (Array.isArray(batch.quotes) ? batch.quotes : []).map((row) => [row.instrument_key, row]) : []))
        const first = responses[0]
        const partial = responses.length !== groups.length || responses.some((batch) => batch.status !== 'ok')
        const info = first?.message || (partial && 'Some quotes could not be refreshed.')
        window.clearTimeout(expireTimer)
        setState({ fingerprint, quotes, status: first?.session_status || 'unknown', source: first?.source || 'Upstox', asOf: first?.as_of, info })
        expireTimer = window.setTimeout(() => {
          if (active) setState({ fingerprint, quotes: {}, status: 'stale', info: 'Quote refresh timed out. Prices are hidden until the next update.' })
        }, EXPIRE_AFTER)
      } finally {
        window.clearTimeout(timeout)
        if (request === controller) request = null
      }
    }
    function onVisibility() {
      window.clearTimeout(expireTimer)
      if (document.visibilityState === 'visible') {
        void run()
      } else {
        request?.abort()
        request = null
        setState({ fingerprint, quotes: {}, status: 'paused' })
      }
    }
    void run()
    const timer = window.setInterval(run, QUOTE_INTERVAL)
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      active = false
      request?.abort()
      window.clearTimeout(expireTimer)
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [fingerprint])
  return state?.fingerprint === fingerprint ? state : { quotes: {}, status: fingerprint ? 'loading' : 'idle' }
}

function orderId() {
  const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16))
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
}

export function usePaperPortfolio() {
  const [portfolio, setPortfolio] = useState(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const lock = useRef(false)
  const uncertain = useRef(new Map())
  const pendingId = (intent) => {
    try { return sessionStorage.getItem(`axeiro-paper-pending:${intent}`) || uncertain.current.get(intent) } catch { return uncertain.current.get(intent) }
  }
  const rememberId = (intent, id) => {
    if (id) uncertain.current.set(intent, id)
    else uncertain.current.delete(intent)
    try {
      if (id) sessionStorage.setItem(`axeiro-paper-pending:${intent}`, id)
      else sessionStorage.removeItem(`axeiro-paper-pending:${intent}`)
    } catch { /* The in-memory key still covers this tab. */ }
  }
  useEffect(() => {
    const signal = new AbortController()
    getJson('/api/paper/portfolio', { signal: signal.signal })
      .then((data) => { if (!signal.signal.aborted) setPortfolio(data) })
      .catch(() => { if (!signal.signal.aborted) setError('The paper portfolio could not be loaded. Refresh and try again.') })
      .finally(() => { if (!signal.signal.aborted) setLoading(false) })
    return () => signal.abort()
  }, [])
  async function submit(instrumentKey, side, lots) {
    if (lock.current) return null
    lock.current = true
    setBusy(true)
    setError('')
    const intent = `${instrumentKey}|${side}|${lots}`
    const controller = new AbortController()
    const timeout = window.setTimeout(() => controller.abort(), 10000)
    try {
      const id = pendingId(intent) || orderId()
      rememberId(intent, id)
      const data = await getJson('/api/paper/orders', {
        method: 'POST', signal: controller.signal, headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ instrument_key: instrumentKey, side, lots, client_order_id: id }),
      })
      rememberId(intent, null)
      setPortfolio(data.portfolio)
      return data.trade
    } catch (err) {
      if (err.status >= 400 && err.status < 500) rememberId(intent, null)
      setError(err.status ? err.message : 'Could not confirm the paper order. Retrying the same order will reuse its reference.')
      return null
    } finally {
      window.clearTimeout(timeout)
      lock.current = false
      setBusy(false)
    }
  }
  return { portfolio, loading, busy, error, submit }
}

export const liveQuote = (row) => row?.status === 'live' ? row : null

export function useExpiryClosed(cutoff) {
  const [passed, setPassed] = useState(null)
  useEffect(() => {
    const time = Date.parse(cutoff)
    if (!Number.isFinite(time)) return
    let timer
    const check = () => {
      const remaining = time - Date.now()
      if (remaining <= 0) setPassed(cutoff)
      else timer = window.setTimeout(check, Math.min(remaining, 2147483647))
    }
    check()
    return () => window.clearTimeout(timer)
  }, [cutoff])
  return Boolean(cutoff && passed === cutoff)
}
