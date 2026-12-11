import { useEffect, useState } from 'react'

export function useOptionStream(keys) {
  const valid = [...new Set(keys.filter((key) => key === 'NSE_INDEX|Nifty 50' || /^(?:NSE_FO\|\d{1,12}|NSE_EQ\|[A-Z0-9]{12})$/.test(key || '')))]
  const fingerprint = valid.slice(0, 25).sort().join(',')
  const [state, setState] = useState(null)
  useEffect(() => {
    if (!fingerprint) return
    const accepted = new Set(fingerprint.split(','))
    let connection = null
    let current = { fingerprint, quotes: {}, status: 'connecting', session: 'unknown' }
    function publish(fields) {
      current = { ...current, ...fields }
      setState(current)
    }
    const detach = () => { connection?.close(); connection = null }
    function connect() {
      detach()
      if (document.visibilityState !== 'visible') { publish({ status: 'paused', quotes: {} }); return }
      if (!window.EventSource) { publish({ status: 'unavailable', quotes: {}, info: 'This browser does not support market streaming.' }); return }
      publish({ status: 'connecting', quotes: {}, info: '', asOf: null, session: 'unknown' })
      const feed = new EventSource('/api/stream/options?' + new URLSearchParams({ instrument_keys: fingerprint }))
      connection = feed
      function read(event) {
        try { return JSON.parse(event.data) } catch { return null }
      }
      feed.addEventListener('status', (event) => {
        if (connection !== feed) return
        const data = read(event)
        if (!data?.status) return
        const keep = data.status === 'connected' && data.session_status === 'open'
        publish({ status: data.status, session: data.session_status || 'unknown', asOf: data.as_of || current.asOf, info: data.message || '', source: data.source || current.source, quotes: keep ? current.quotes : {} })
        if (data.status === 'needs_token' || data.status === 'unavailable') detach()
      })
      feed.addEventListener('tick', (event) => {
        if (connection !== feed) return
        const data = read(event)
        if (!accepted.has(data?.instrument_key) || data.session_status !== 'open') return
        const now = Date.now()
        const snapshot = Date.parse(data.quote_as_of)
        const trade = Date.parse(data.last_trade_at)
        if (!Number.isFinite(snapshot) || now - snapshot > 30000 || snapshot - now > 10000) return
        const index = data.instrument_key === 'NSE_INDEX|Nifty 50'
        const cutoff = Date.parse(data.expiry_cutoff_at)
        if (Number.isFinite(cutoff) && Math.max(snapshot, now) >= cutoff) return
        const freshTrade = Number.isFinite(trade) && now - trade <= 30000 && trade - now <= 10000
        const freshIndexUpdate = index && !Number.isFinite(trade) && data.kind === 'update'
        const ltp = freshTrade || freshIndexUpdate ? data.ltp : null
        const expires = Math.min(Math.min(now, snapshot) + 30000, Number.isFinite(cutoff) ? cutoff : Infinity)
        const tick = { ...data, ltp, status: 'live', expires, tradeExpires: index ? expires : trade + 30000 }
        publish({ quotes: { ...current.quotes, [data.instrument_key]: tick }, status: 'connected', session: 'open', info: '', asOf: data.quote_as_of, source: data.source || current.source })
      })
      feed.onerror = () => {
        if (connection === feed) publish({ status: 'reconnecting', session: 'unknown', quotes: {}, info: 'Prices are hidden until fresh ticks arrive.' })
      }
    }
    const prune = window.setInterval(() => {
      const now = Date.now()
      let changed = false
      const quotes = {}
      for (const [key, row] of Object.entries(current.quotes)) {
        if (row.expires <= now) { changed = true; continue }
        if (row.ltp != null && row.tradeExpires <= now) { changed = true; quotes[key] = { ...row, ltp: null } }
        else quotes[key] = row
      }
      if (changed) publish({ quotes })
    }, 1000)
    const start = window.setTimeout(connect, 0)
    document.addEventListener('visibilitychange', connect)
    return () => { window.clearTimeout(start); window.clearInterval(prune); document.removeEventListener('visibilitychange', connect); detach() }
  }, [fingerprint])
  const result = state?.fingerprint === fingerprint ? state : { quotes: {}, status: fingerprint ? 'connecting' : 'idle', session: 'unknown' }
  return { ...result, omitted: Math.max(0, valid.length - 25), streaming: true }
}
