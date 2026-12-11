import { useEffect, useRef, useState } from 'react'
import { FiActivity, FiArrowUpRight, FiBarChart2, FiClock, FiLayers, FiRefreshCw, FiSearch, FiTrendingUp } from 'react-icons/fi'
import { PaperTrading, QuoteFeed } from './PaperTrading.jsx'
import { liveQuote, useExpiryClosed, useLiveOptionQuotes, usePaperPortfolio } from './paperApi.js'
import { useOptionStream } from './optionStream.js'
import StrategyLab from './StrategyLab.jsx'
import Watchlist from './Watchlist.jsx'
import './App.css'

const ist = 'Asia/Kolkata'
const NIFTY_50 = { symbol: 'NIFTY 50', name: 'Nifty 50 Index', instrument_key: 'NSE_INDEX|Nifty 50' }
const points = (value) => isNum(value) ? `${fmt(value)} pts` : '—'
const money = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 2 })
const number = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 })
const dateFormat = new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short', year: 'numeric', timeZone: ist })
const timeFormat = new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit', timeZone: ist })
const humanize = (value) => String(value || '').replaceAll('_', ' ').replaceAll('-', ' ')
const isNum = (value) => typeof value === 'number' && Number.isFinite(value)
const fmt = (value) => isNum(value) ? number.format(value) : '—'
const inr = (value) => isNum(value) ? money.format(value) : '—'
const percent = (value) => isNum(value) ? `${fmt(value)}%` : '—'
const signedPercent = (value) => isNum(value) && value > 0 ? `+${percent(value)}` : percent(value)
const dateText = (value) => value && !Number.isNaN(new Date(value).getTime()) ? dateFormat.format(new Date(value)) : ''
const timeText = (value) => {
  if (!value || Number.isNaN(new Date(value).getTime())) return ''
  return /^\d{4}-\d{2}-\d{2}$/.test(value) ? dateText(value) : `${timeFormat.format(new Date(value))} IST`
}
const api = (path, params) => `/api/${path}?${new URLSearchParams(params)}`

function useResource(url, refresh = 0, delay = 0, keep = false) {
  const [result, setResult] = useState(null)
  useEffect(() => {
    if (!url) return
    const signal = new AbortController()
    const timer = setTimeout(async () => {
      try {
        const response = await fetch(url, { signal: signal.signal, headers: { Accept: 'application/json' } })
        if (!response.ok) throw new Error('The data provider could not be reached. Try refreshing.')
        const data = await response.json()
        if (!signal.signal.aborted) setResult({ url, refresh, data })
      } catch (error) {
        if (!signal.signal.aborted) setResult({ url, refresh, error: error.message })
      }
    }, delay)
    return () => {
      clearTimeout(timer)
      signal.abort()
    }
  }, [url, refresh, delay])
  if (!url) return {}
  return result?.url === url ? result.refresh === refresh ? result : keep && result.data ? { ...result, refreshing: true } : { loading: true } : { loading: true }
}

function Panel({ icon, title, aside, children }) {
  return <section className="panel">
    <div className="panel-head">
      <h2><span className="panel-icon">{icon}</span>{title}</h2>
      {aside}
    </div>
    {children}
  </section>
}

function Status({ resource, fallback }) {
  if (resource.loading) return <p className="state" role="status">Loading…</p>
  if (resource.error) return <p className="state error" role="status">{resource.error}</p>
  if (resource.data?.message || fallback) return <p className="state" role="status">{resource.data?.message || fallback}</p>
  return null
}

function Meta({ data }) {
  if (!data) return null
  const asOf = timeText(data.as_of)
  const parts = [data.source, asOf && `As of ${asOf}`].filter(Boolean)
  return parts.length ? <div className="meta">{parts.join(' · ')}</div> : null
}

function CandleChart({ candles, forming, interval, levels, patterns, index }) {
  const valid = (row) => row && [row.open, row.high, row.low, row.close].every(isNum)
  const completed = (candles || []).filter(valid).slice(-45)
  const data = valid(forming) && !completed.some((row) => row.date === forming.date) ? [...completed, { ...forming, provisional: true }] : completed
  const labels = new Map((patterns || []).map((item) => [item.date, item]))
  const daily = interval === '1d'
  const label = daily ? dateText : timeText
  if (!data.length) return null
  const x0 = 9, w = 610, y0 = 14, h = 150
  const low = Math.min(...data.map((c) => c.low))
  const high = Math.max(...data.map((c) => c.high))
  const spread = high - low || 1
  const y = (price) => y0 + h - (price - low) / spread * h
  const dx = w / data.length
  const maxVol = Math.max(1, ...data.map((c) => isNum(c.volume) ? c.volume : 0))
  return <figure className="chart">
    <svg viewBox="0 0 687 223" role="img" aria-label={`${daily ? "Daily" : interval} chart with ${completed.length} completed candles${data.at(-1)?.provisional ? " and one forming candle" : ""}`}>
      {[0, 1, 2, 3].map((i) => {
        const price = high - spread * i / 3
        return <g key={i}><line className="chart-grid" x1={x0} y1={y(price)} x2={x0 + w} y2={y(price)} /><text x={x0+w+8} y={y(price)+4}>{fmt(price)}</text></g>
      })}
      {['support', 'resistance'].flatMap((kind) => (levels?.[kind] || []).slice(0, 2).filter((row) => row.price >= low && row.price <= high).map((row) => <line className={`level-line ${kind}`} key={`${kind}-${row.price}`} x1={x0} x2={x0+w} y1={y(row.price)} y2={y(row.price)}><title>{kind} {index ? points(row.price) : inr(row.price)}</title></line>))}
      {data.map((c, i) => {
        const x = x0 + (i + .5) * dx
        const body = Math.min(10, dx * .62)
        const vh = isNum(c.volume) ? 27 * c.volume / maxVol : 0
        return <g key={`${c.date}-${i}`} className={`${c.close >= c.open ? 'candle-up' : 'candle-down'}${c.provisional ? ' forming-candle' : ''}`}>
          <title>{`${label(c.date) || c.date}${c.provisional ? " (forming)" : ""}: O ${fmt(c.open)}, H ${fmt(c.high)}, L ${fmt(c.low)}, C ${fmt(c.close)}, V ${fmt(c.volume)}`}</title>
          <line x1={x} x2={x} y1={y(c.high)} y2={y(c.low)} />
          <rect x={x - body / 2} y={Math.min(y(c.open), y(c.close))} width={body} height={Math.max(1, Math.abs(y(c.open)-y(c.close)))} rx=".5" />
          {labels.has(c.date) && <circle className={c.provisional ? 'pattern-dot provisional' : 'pattern-dot'} cx={x} cy={Math.max(5, y(c.high)-6)} r="2.5"><title>{labels.get(c.date).name}</title></circle>}
          <rect className="volume" x={x - body / 2} y={197 - vh} width={body} height={vh} />
        </g>
      })}
      <text x={x0} y="216">{label(data[0].date)}</text>
      {data.length > 1 && <text x={x0 + w} y="216" textAnchor="end">{label(data.at(-1).date)}</text>}
    </svg>
    <figcaption>{daily ? 'Daily' : interval} OHLC{index ? '' : ' and volume'} · {completed.length} closed candles{data.at(-1)?.provisional ? ' · dashed candle is forming' : ''} · solid dots mark closed patterns; hollow dots are provisional</figcaption>
  </figure>
}

function Technical({ resource, interval, onInterval, index }) {
  const value = index ? points : inr
  const data = resource.data
  const indicators = data?.indicators
  return <Panel icon={<FiActivity />} title="Technical analysis" aside={<div className="timeframes" aria-label="Candle timeframe">{[['5m','5 min'],['15m','15 min'],['1d','Daily']].map(([value,label]) => <button type="button" key={value} className="btn secondary compact" aria-pressed={interval === value} onClick={() => onInterval(value)}>{label}</button>)}</div>}>
    <Status resource={resource} fallback={data && !indicators && !data.candles?.length ? 'No completed candles are available for this selection.' : ''} />
    {isNum(indicators?.close) && <div className="price-row">
      <div><span className="eyebrow">Last completed close</span><strong>{value(indicators.close)}</strong></div>
      <span className={indicators.change_pct > 0 ? 'positive' : indicators.change_pct < 0 ? 'negative' : 'muted'}>{signedPercent(indicators.change_pct)} vs previous closed candle</span>
    </div>}
    <CandleChart index={index} candles={data?.candles} forming={data?.forming_candle} interval={interval} levels={data?.levels} patterns={[...(data?.patterns || []), ...(data?.forming_patterns || [])]} />
    <p className="model-note">Candles refresh every 20 seconds while visible. A forming candle may change before it closes.</p>
    {data && <div className="technical-detail">
      <div><h3>Candlestick patterns</h3>
      {data.forming_candle && <p className="forming-note"><strong>Forming:</strong> {data.forming_patterns?.length ? data.forming_patterns.map((item) => item.name).join(' · ') : 'No matching pattern yet'} <small>· not confirmed</small></p>}
      {data.patterns?.length ? <ul>{data.patterns.slice(-5).reverse().map((item, i) => <li key={`${item.name}-${item.date}-${i}`}><strong>{item.name}</strong><small>{humanize(item.direction)} · {timeText(item.date)} · closed</small></li>)}</ul> : <p>No confirmed patterns in the current results.</p>}</div>
      <div><h3>Support and resistance</h3>{['support','resistance'].map((kind) => <p key={kind}><strong>{humanize(kind)}:</strong> {data.levels?.[kind]?.length ? data.levels[kind].map((level) => value(level.price)).join(' · ') : '—'}</p>)}<small>Derived from completed candles. These are price levels, not trade signals.</small></div>
    </div>}
    {indicators && <dl className="metrics">
      {[
        ['Trend', humanize(indicators.trend) || '—'],
        ['RSI (14)', fmt(indicators.rsi14)],
        ['SMA (20)', value(indicators.sma20)],
        ['SMA (50)', value(indicators.sma50)],
        ['20-candle low', value(indicators.support20)],
        ['20-candle high', value(indicators.resistance20)],
        ...(!index ? [['Volume vs 20-candle avg', isNum(indicators.volume_ratio20) ? `${fmt(indicators.volume_ratio20)}×` : '—']] : []),
      ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
    </dl>}
    <Meta data={data} />
  </Panel>
}

function safeHref(value) {
  try {
    const url = new URL(value)
    return (url.protocol === 'https:' || url.protocol === 'http:') && !url.username && !url.password ? url.href : null
  } catch { return null }
}

function News({ resource }) {
  const data = resource.data
  const articles = data?.articles || []
  return <Panel icon={<FiLayers />} title="Company news" aside={<span className="pill">Recent</span>}>
    <Status resource={resource} fallback={data && !articles.length ? 'No matching articles were returned.' : ''} />
    {!!articles.length && <ul className="news-list">
      {articles.map((article, i) => {
        const href = safeHref(article.url)
        const title = article.title || 'Untitled article'
        return <li key={href || `${title}-${i}`}>
          <div className="news-meta"><span>{article.source || 'Publisher unavailable'}</span>{timeText(article.published_at) && <> · <time dateTime={article.published_at}>{timeText(article.published_at)}</time></>}</div>
          {href ? <a href={href} target="_blank" rel="noopener noreferrer">{title}<FiArrowUpRight aria-hidden="true" /></a> : <span className="article-title">{title}</span>}
        </li>
      })}
    </ul>}
    <Meta data={data} />
  </Panel>
}

function OptionPrice({ contract, quote, onTrade, expiryClosed }) {
  const live = expiryClosed ? null : liveQuote(quote)
  const trade = humanize(contract.trade_status)
  return <tr>
    <th scope="row">{fmt(contract.strike)}{isNum(contract.lot_size) && <small className="position-cutoff">Lot: {fmt(contract.lot_size)}</small>}</th>
    <td><span className={`side ${/^(CE|CALL)$/i.test(contract.side) ? 'positive' : 'negative'}`}>{String(contract.side || '—').toUpperCase()}</span></td>
    <td>{inr(contract.previous_close)}</td>
    <td>{percent(contract.implied_volatility)}</td>
    <td className="estimate">{inr(contract.estimated_open)}</td>
    <td>{isNum(contract.estimated_low) && isNum(contract.estimated_high) ? `${inr(contract.estimated_low)}–${inr(contract.estimated_high)}` : '—'}</td>
    <td>{isNum(contract.actual_open) ? <strong>{inr(contract.actual_open)}</strong> : '—'}</td>
    <td>{signedPercent(contract.change_from_previous_close_pct)}</td>
    <td className="trade-status">{expiryClosed ? 'Expiry closed' : trade || '—'}</td>
    <td>{inr(live?.ltp)}</td>
    <td>{inr(live?.bid)} / {inr(live?.ask)}</td>
    <td><button className="btn secondary compact" type="button" aria-label={`Paper trade ${fmt(contract.strike)} ${contract.side}`} onClick={onTrade} disabled={expiryClosed}>Paper trade</button></td>
  </tr>
}

function Options({ resource, expiry, onExpiry, expiries, onScenario, scenario, feed, onTrade, index }) {
  const [scenarioInput, setScenarioInput] = useState(scenario)
  const data = resource.data
  const reference = data?.underlying_reference
  const options = data?.expiries?.length ? data.expiries : expiries
  const contracts = data?.contracts || []
  const expiryClosed = useExpiryClosed(data?.expiry_cutoff_at)
  return <Panel icon={<FiBarChart2 />} title="Opening option premiums" aside={!!options.length && <label className="expiry">Expiry
    <select value={expiry || data?.expiry || ''} onChange={(e) => onExpiry(e.target.value)}>
      {options.map((value) => <option key={value} value={value}>{dateText(value) || value}</option>)}
    </select>
  </label>}>
    <p className="panel-note"><FiClock aria-hidden="true" /> NSE options don’t trade in the pre-open auction. Model values are estimates; actual opens need a same-session trade.</p>
    {data?.expiry_cutoff_at && <p className="panel-note">{expiryClosed ? 'This expiry is closed for paper fills.' : `Expires today. Simulated fills stop at ${timeText(data.expiry_cutoff_at)}.`} Automatic settlement is not simulated.</p>}
    {(data?.status === 'estimated' || (resource.loading && scenario)) && <form className="scenario" onSubmit={(e) => {
      e.preventDefault()
      const price = Number(scenarioInput)
      if (price > 0 && price <= 10_000_000) onScenario(String(price))
    }}>
      <label>What-if underlying {index ? 'level (points)' : 'price (₹)'}
        <input type="number" min=".01" max="10000000" step=".01" inputMode="decimal" value={scenarioInput} onChange={(e) => setScenarioInput(e.target.value)} placeholder="Optional" required />
      </label>
      <button type="submit" className="btn secondary" disabled={resource.loading}>Recalculate</button>
      {scenario && <button type="button" className="btn secondary" disabled={resource.loading} onClick={() => { setScenarioInput(''); onScenario('') }}>Use prior close</button>}
    </form>}
    {data?.status === 'estimated' && isNum(data?.model?.spot_move_pct) && <p className="model-note">Scenario range varies the underlying by ±{percent(data.model.spot_move_pct)}. It is not a confidence interval.</p>}
    <Status resource={resource} fallback={data && !contracts.length ? 'No opening premium data is available for this selection.' : ''} />
    {reference && <div className="reference"><span>Underlying reference</span><strong>{index ? points(reference.price) : inr(reference.price)}</strong><span>{reference.kind === 'user_scenario' ? 'User-entered scenario, not a live quote' : humanize(reference.kind)}{timeText(reference.as_of) ? ` · ${timeText(reference.as_of)}` : ''}</span></div>}
    {!!contracts.length && <QuoteFeed feed={feed} />}
    {!!contracts.length && <div className="table-scroll" tabIndex={0} role="region" aria-label="Opening option premiums">
      <table>
        <thead><tr>{['Strike', 'Side', 'Prev. close', 'IV', 'Model estimate', 'Scenario range', 'Actual open', 'Open vs prev.', 'Opening status', 'Live LTP', 'Live bid / ask', 'Action'].map((label) => <th key={label} scope="col">{label}</th>)}</tr></thead>
        <tbody>{contracts.map((contract) => <OptionPrice expiryClosed={expiryClosed} key={contract.instrument_key || `${contract.strike}-${contract.side}`} contract={contract} quote={feed.quotes[contract.instrument_key]} onTrade={() => onTrade(contract, data.expiry)} />)}</tbody>
      </table>
    </div>}
    <Meta data={data} />
  </Panel>
}

function MarketContext({ resource }) {
  const data = resource.data
  const global = data?.global
  const direction = (value) => value === 'up' ? 'positive' : value === 'down' ? 'negative' : 'muted'
  return <Panel icon={<FiActivity />} title="Market context and sentiment" aside={<span className="pill">Market indicators</span>}>
    <p className="model-note">Nifty and global index moves show market tone. India VIX reflects expected volatility, not direction.</p>
    <Status resource={resource} />
    {data && <div className="context-grid">
      {[data.nifty, data.india_vix, global].filter(Boolean).map((row) => <article className="context-card" key={row.label}>
        <h3>{row.label}</h3>
        <p className="context-value">{isNum(row.value) ? fmt(row.value) : row === global ? humanize(row.trend) : '—'} {isNum(row.change_pct) && <small className={row === data.india_vix ? 'muted' : direction(row.trend)}>{signedPercent(row.change_pct)} vs prior close</small>}</p>
        {isNum(row.intraday_change_pct) && <small className={direction(row.trend)}>{signedPercent(row.intraday_change_pct)} intraday · completed 5m candles</small>}
        <small>{[humanize(row.status), row.source, timeText(row.observed_at)].filter(Boolean).join(' · ')}</small>
        {row.trend_basis && <small>{row.trend_basis}</small>}
        {!!row.components?.length && <ul>{row.components.map((index) => <li key={index.symbol || index.label}><strong>{index.label || index.symbol}</strong> <span className={direction(index.trend)}>{signedPercent(index.change_pct)}</span><small>{[humanize(index.status), timeText(index.observed_at), isNum(index.data_delay_seconds) && ('Delay: ~' + index.data_delay_seconds + 's')].filter(Boolean).join(' · ')}</small></li>)}</ul>}
      </article>)}
    </div>}
    {!!data?.warnings?.length && <p className="model-note">{data.warnings.join(' · ')}</p>}
    <Meta data={data} />
  </Panel>
}

function Workspace({ stock, account, ticket, setTicket }) {
  const [refresh, setRefresh] = useState(0)
  const [expiry, setExpiry] = useState('')
  const [interval, setInterval] = useState('1d')
  const [chartRefresh, setChartRefresh] = useState(0)
  const [contextRefresh, setContextRefresh] = useState(0)
  const context = useResource('/api/context', contextRefresh, 0, true)
  useEffect(() => {
    const tick = () => { if (document.visibilityState === 'visible') setContextRefresh((n) => n + 1) }
    const timer = window.setInterval(tick, 30000)
    document.addEventListener('visibilitychange', tick)
    return () => { window.clearInterval(timer); document.removeEventListener('visibilitychange', tick) }
  }, [])
  const [scenario, setScenario] = useState('')
  const [knownExpiries, setKnownExpiries] = useState([])
  const input = { instrument_key: stock?.instrument_key }
  const technical = useResource(stock ? api('market/technical', { ...input, interval }) : null, `${refresh}:${chartRefresh}`, 0, true)
  useEffect(() => {
    if (!stock) return
    const tick = () => { if (document.visibilityState === 'visible') setChartRefresh((n) => n + 1) }
    const timer = window.setInterval(tick, 20000)
    document.addEventListener('visibilitychange', tick)
    return () => { window.clearInterval(timer); document.removeEventListener('visibilitychange', tick) }
  }, [stock, interval])
  const options = useResource(stock ? api('market/options', { ...input, ...(expiry && { expiry }), ...(scenario && { indicative_spot: scenario }) }) : null, refresh)
  const index = stock?.instrument_key === NIFTY_50.instrument_key
  const news = useResource(stock && !index ? api('news', { symbol: stock.symbol, instrument_key: stock.instrument_key }) : null, refresh)
  const keys = [
    ticket?.instrument_key,
    stock?.instrument_key,
    ...(account.portfolio?.positions || []).map((position) => position.instrument_key),
    ...(options.data?.contracts || []).map((contract) => contract.instrument_key),
  ]
  const feed = useOptionStream(keys)
  const spot = liveQuote(feed.quotes[stock?.instrument_key])
  const ticketFeed = useLiveOptionQuotes(ticket?.instrument_key ? [ticket.instrument_key] : [])
  const checkedOpen = useRef(null)
  const openDate = options.data?.session_date
  useEffect(() => {
    if (feed.session !== 'open' || !openDate || checkedOpen.current === openDate || options.data?.status !== 'estimated') return
    const timer = window.setTimeout(() => {
      checkedOpen.current = openDate
      setRefresh((n) => n + 1)
    }, 1000)
    return () => window.clearTimeout(timer)
  }, [feed.session, options.data?.status, openDate])
  function selectExpiry(value) {
    setKnownExpiries(options.data?.expiries || knownExpiries)
    setExpiry(value)
  }
  function selectScenario(value) {
    setKnownExpiries(options.data?.expiries || knownExpiries)
    setScenario(value)
  }
  return <>
    <MarketContext resource={context} />
    {stock && <>
    <section className="stock-head">
      <div><span className="eyebrow">Selected {index ? 'index' : 'stock'} · NSE</span><h2>{stock.symbol}</h2>{stock.name && stock.name !== stock.symbol && <p>{stock.name}</p>}{isNum(spot?.ltp) && <p className="spot-live"><strong>{index ? points(spot.ltp) : inr(spot.ltp)}</strong> · {index ? 'Streamed index level' : 'Streamed stock LTP'} · {timeText(index ? spot.quote_as_of : spot.last_trade_at)}</p>}</div>
      <button className="btn secondary" onClick={() => setRefresh((n) => n + 1)} disabled={technical.loading || options.loading || news.loading}><FiRefreshCw aria-hidden="true" /> Refresh data</button>
    </section>
    <div className={index ? undefined : "two-col"}><Technical resource={technical} interval={interval} onInterval={setInterval} index={index} />{!index && <News resource={news} />}</div>
    <Options index={index} resource={options} expiry={expiry} expiries={knownExpiries} onExpiry={selectExpiry} scenario={scenario} onScenario={selectScenario} feed={feed} onTrade={(contract, contractExpiry) => setTicket({ ...contract, expiry: contractExpiry, orderSide: 'BUY', symbol: stock.symbol })} />
    </>}
    {!stock && <section className="empty">
      <div className="empty-icon"><FiSearch aria-hidden="true" /></div><h2>Select a stock to get started</h2><p>Search by company name or symbol to see its technicals, recent headlines, and options if listed.</p>
    </section>}
    <StrategyLab instrument={stock} />
    <PaperTrading account={account} ticket={ticket} onTicket={setTicket} onDismiss={() => setTicket(null)} feed={feed} ticketFeed={ticketFeed} />
  </>
}

export default function App() {
  const [query, setQuery] = useState('')
  const [mode, setMode] = useState('stocks')
  const [stock, setStock] = useState(null)
  const [open, setOpen] = useState(false)
  const [ticket, setTicket] = useState(null)
  const account = usePaperPortfolio()
  const term = query.trim()
  const search = useResource(open && term ? api('market/stocks', { q: term }) : null, 0, 250)
  const stocks = search.data?.stocks || []
  const uniqueResult = stocks.length === 1 ? stocks[0] : stocks.find((s) => s.symbol.toUpperCase() === term.toUpperCase())
  function select(next) {
    setStock(next)
    setQuery(next.symbol)
    setOpen(false)
  }
  function switchMode(next) {
    if (mode === next) return
    setMode(next)
    setOpen(false)
    setStock(next === 'indices' ? NIFTY_50 : null)
  }
  return <div className="app-shell">
    <header className="site-head">
      <div className="brand"><span className="logo"><FiTrendingUp aria-hidden="true" /></span><span>AXEIRO <strong>ALGO</strong></span></div>
      <span className="head-label"><i /> NSE stock and index research</span>
    </header>
    <main>
      <section className="hero">
        <div>
          <span className="eyebrow hero-label">Market workspace</span>
          <h1>Research a stock or index.</h1>
          <p>Analyze NSE charts, read company news, and practice stock or NIFTY 50 options using streamed Upstox prices and virtual money.</p>
          <a className="lab-shortcut" href="#setup-watch">Open setup watchlist <FiArrowUpRight aria-hidden="true"/></a>
        </div>
        <div className="search-area">
          <div className="timeframes asset-switch" aria-label="Market type">
            <button type="button" className="btn secondary compact" aria-pressed={mode === 'stocks'} onClick={() => switchMode('stocks')}>Stocks</button>
            <button type="button" className="btn secondary compact" aria-pressed={mode === 'indices'} onClick={() => switchMode('indices')}>Indices</button>
          </div>
          {mode === 'indices' ? <div className="search-row index-picker"><FiTrendingUp aria-hidden="true" /><strong>NIFTY 50</strong><small>NSE index options</small></div> : <>
          <form className="search-form" role="search" onSubmit={(e) => { e.preventDefault(); if (open && uniqueResult) select(uniqueResult); else setOpen(true) }}>
            <label htmlFor="stock-search">Find an NSE stock</label>
            <div className="search-row"><FiSearch aria-hidden="true" /><input id="stock-search" placeholder="e.g. RELIANCE or Infosys" value={query} onChange={(e) => { setQuery(e.target.value); setOpen(true) }} autoComplete="off" maxLength={100} onKeyDown={(e) => { if (e.key === 'Escape') setOpen(false) }} /><button className="btn primary" type="submit">Search</button></div>
          </form>
          {open && term && <div className="search-results" aria-label="Stock search results">
            {stocks.length ? <ul>{stocks.slice(0, 10).map((item) => <li key={item.instrument_key}><button type="button" onClick={() => select(item)}><span><strong>{item.symbol}</strong><small>{item.name}</small></span><FiArrowUpRight aria-hidden="true" /></button></li>)}</ul> : <Status resource={search} fallback={search.data ? 'No matching NSE stocks. Try the exact symbol.' : ''} />}
          </div>}
          </>}
        </div>
      </section>
      <Watchlist instrument={stock} />
      <Workspace key={stock?.instrument_key || 'no-stock'} stock={stock} account={account} ticket={ticket} setTicket={setTicket} />
    </main>
    <footer><span>AXEIRO ALGO</span><span>Simulated trading only. No real orders are placed.</span></footer>
  </div>
}
