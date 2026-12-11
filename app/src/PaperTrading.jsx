import { useEffect, useRef, useState } from 'react'
import { FiActivity, FiArrowDownLeft, FiArrowUpRight, FiCreditCard } from 'react-icons/fi'
import { liveQuote, QUOTE_INTERVAL, useExpiryClosed } from './paperApi.js'

const nf = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 })
const cf = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 2 })
const ist = new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: 'numeric', second: 'numeric', timeZone: 'Asia/Kolkata' })
const date = new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'Asia/Kolkata' })
const finite = (value) => typeof value === 'number' && Number.isFinite(value)
const f = (value) => finite(value) ? nf.format(value) : '—'
const rupee = (value) => finite(value) ? cf.format(value) : '—'
const profit = (value) => finite(value) ? value >= 0 ? 'positive' : 'negative' : 'muted'
const time = (value) => value && Number.isFinite(Date.parse(value)) ? `${ist.format(new Date(value))} IST` : ''
const expiryText = (value) => value && Number.isFinite(Date.parse(value)) ? date.format(new Date(value)) : ''
const expiryClose = (position) => position?.expiry_cutoff_at || null
const labels = { connecting: 'Connecting to option stream', connected: 'Market stream connected', reconnecting: 'Reconnecting to option stream', needs_token: 'Upstox token needed', unavailable: 'Option stream unavailable', idle: 'Select a contract to see prices', loading: 'Loading live quotes', open: 'Regular session open', pre_open: 'Pre-open · No live option fills', closed: 'Market closed', halted: 'Market halted', unknown: 'Market status unavailable', stale: 'Quotes unavailable', paused: 'Live updates paused' }
const details = (contract) => [contract.symbol, f(contract.strike), contract.side, expiryText(contract.expiry)].filter(Boolean).join(' · ')

export function QuoteFeed({ feed }) {
  const asOf = time(feed.asOf)
  return feed.status !== 'idle' && <div className="quote-feed"><FiActivity aria-hidden="true" />
    <span><strong>{feed.status === 'connected' && feed.session !== 'open' && feed.session !== 'unknown' ? labels[feed.session] : labels[feed.status] || 'Quotes unavailable'}</strong>
      <small>{[feed.source, feed.streaming && feed.session === 'open' ? 'Regular NSE session' : '', asOf && `As of ${asOf}`, feed.streaming ? 'Upstox V3 events while visible' : `Separate execution quote · Refreshes every ${QUOTE_INTERVAL / 1000}s while visible`, feed.omitted && `${feed.omitted} contracts beyond the 25-contract stream limit`].filter(Boolean).join(' · ')}{feed.info ? ` · ${feed.info}` : ''}</small>
    </span>
  </div>
}

export function PaperTrading({ account, feed, ticketFeed, ticket, onTicket, onDismiss }) {
  const portfolio = account.portfolio
  const positions = portfolio?.positions || []
  const trades = portfolio?.trades || []
  const mark = (position) => {
    const price = liveQuote(feed.quotes[position.instrument_key])?.ltp
    return finite(price) ? (price - position.average_price) * position.quantity : null
  }
  const allMarked = positions.every((position) => finite(mark(position)))
  const unrealized = allMarked ? positions.reduce((sum, position) => sum + mark(position), 0) : null
  return <section className="panel paper-panel" aria-labelledby="paper-trading">
    <div className="panel-head">
      <h2 id="paper-trading"><span className="panel-icon"><FiCreditCard aria-hidden="true" /></span>Paper trading</h2><span className="pill">Virtual money</span>
    </div>
    <p className="panel-note">Long NSE stock and NIFTY 50 options. Simulated buys use the current ask; closes use the current bid. No real orders. Fees and expiry settlement are not simulated.</p>
    {account.loading && <p className="state" role="status">Loading paper portfolio…</p>}
    {account.error && <p className="state error" role="alert">{account.error}</p>}
    {portfolio && <dl className="metrics wallet">
      <div><dt>Starting balance</dt><dd>{rupee(portfolio.starting_cash)}</dd></div>
      <div><dt>Available cash</dt><dd>{rupee(portfolio.cash)}</dd></div>
      <div><dt>Realized P&amp;L</dt><dd className={profit(portfolio.realized_pnl)}>{rupee(portfolio.realized_pnl)}</dd></div>
      <div><dt>Unrealized P&amp;L (live LTP)</dt><dd className={profit(unrealized)}>{rupee(unrealized)}</dd>{!allMarked && <small>Waiting for fresh streamed trades</small>}</div>
    </dl>}
    {ticket && <OrderTicket key={`${ticket.instrument_key}-${ticket.orderSide}`} account={account} feed={ticketFeed} ticket={ticket} position={positions.find((p) => p.instrument_key === ticket.instrument_key)} onDismiss={onDismiss} />}
    <h3>Open positions</h3>
    {!!positions.length && <QuoteFeed feed={feed} />}
    {positions.some(expiryClose) && <p className="panel-note">Close NIFTY 50 positions before their expiry cutoff. Any lots left open remain unsettled in this simulator.</p>}
    {!positions.length && portfolio && <p className="state">No open positions. Select a contract in the options table to practice a trade.</p>}
    {!!positions.length && <div className="table-scroll" role="region" aria-label="Paper positions" tabIndex={0}><table>
      <thead><tr>{['Contract','Lots (units)','Avg. cost per unit','Live mark (LTP)','Unrealized P&L','Action'].map((label) => <th key={label} scope="col">{label}</th>)}</tr></thead>
      <tbody>{positions.map((position) => <tr key={position.instrument_key}>
        <th scope="row">{details(position)}</th><td>{f(position.lots)} ({f(position.quantity)})</td><td>{rupee(position.average_price)}</td><td>{rupee(liveQuote(feed.quotes[position.instrument_key])?.ltp)}</td><td className={profit(mark(position))}>{rupee(mark(position))}</td>
        <td><PositionAction position={position} onTicket={onTicket} /></td>
      </tr>)}</tbody>
    </table></div>}
    <h3>Simulated fills</h3>
    {!trades.length && portfolio && <p className="state">No paper trades yet.</p>}
    {!!trades.length && <div className="table-scroll" role="region" aria-label="Paper trade history" tabIndex={0}><table>
      <thead><tr>{['Time','Contract','Action','Lots (units)','Fill per unit','Realized P&L'].map((label) => <th key={label} scope="col">{label}</th>)}</tr></thead>
      <tbody>{trades.map((trade) => <tr key={trade.client_order_id}>
        <td>{time(trade.executed_at) || '—'}</td><th scope="row">{trade.expiry ? details({ ...trade, side: trade.option_side || trade.contract_side }) : trade.symbol || trade.instrument_key}</th><td>{trade.side === 'BUY' ? 'Buy' : 'Close'}</td>
        <td>{f(trade.lots)} ({f(trade.quantity)})</td><td>{rupee(trade.price)}</td><td className={profit(trade.realized_pnl)}>{trade.side === 'SELL' ? rupee(trade.realized_pnl) : '—'}</td>
      </tr>)}</tbody>
    </table></div>}
  </section>
}

function PositionAction({ position, onTicket }) {
  const closed = useExpiryClosed(expiryClose(position))
  return closed ? <small>Expired · not settled</small> : <>
    <button type="button" className="btn secondary compact" onClick={() => onTicket({ ...position, orderSide: 'SELL' })}>Close</button>
    {expiryClose(position) && <small className="position-cutoff">Expiry cutoff: {time(expiryClose(position))}</small>}
  </>
}

function OrderTicket({ ticket, account, feed, position, onDismiss }) {
  const [lots, setLots] = useState('1')
  const [filled, setFilled] = useState(null)
  const heading = useRef(null)
  useEffect(() => { heading.current?.focus() }, [])
  const closing = ticket.orderSide === 'SELL'
  const quote = feed.quotes[ticket.instrument_key]
  const expired = useExpiryClosed(expiryClose(quote) || expiryClose(position) || expiryClose(ticket))
  const live = expired ? null : liveQuote(quote)
  const lotSize = live?.lot_size || position?.lot_size
  const price = closing ? live?.bid : live?.ask
  const depth = closing ? live?.bid_quantity : live?.ask_quantity
  const size = Number(lots)
  const units = size * lotSize
  const max = closing ? Math.min(100, position?.lots || 0) : 100
  const sizeOK = Number.isInteger(size) && size >= 1 && size <= max
  const total = sizeOK && finite(price) && finite(lotSize) ? price * units : null
  const liquid = finite(depth) && finite(units) && depth >= units
  const cashOK = closing || (total !== null && total <= account.portfolio?.cash)
  let reason = ''
  if (expired || quote?.status === 'expiry_closed') reason = 'This NIFTY 50 contract is past its expiry cutoff. No paper fills.'
  else if (!live || !finite(lotSize)) reason = 'Waiting for a fresh option quote.'
  else if (!finite(live.bid) || !finite(live.ask) || live.bid < .01 || live.bid > live.ask) reason = 'Waiting for a valid bid and ask.'
  else if (!sizeOK) reason = max ? `Enter 1–${max} whole lots.` : 'There are no lots left to close.'
  else if (!liquid) reason = 'Not enough displayed size at the best price for these lots.'
  else if (!cashOK) reason = 'Not enough virtual cash for these lots.'
  return <div className="ticket" aria-labelledby="paper-ticket-title">
    <div className="panel-head"><div><span className="eyebrow">Simulated order</span><h3 id="paper-ticket-title" ref={heading} tabIndex={-1}>{closing ? 'Close long position' : 'Buy to open'} · {details(ticket)}</h3></div>
      <button className="btn secondary compact" type="button" onClick={onDismiss} disabled={account.busy}>Dismiss</button></div>
    <QuoteFeed feed={feed} />
    <dl className="metrics"><div><dt>Last traded price</dt><dd>{rupee(live?.ltp)}</dd></div><div><dt>Bid / ask per unit</dt><dd>{rupee(live?.bid)} / {rupee(live?.ask)}</dd></div><div><dt>Lot size (units)</dt><dd>{f(lotSize)}</dd></div><div><dt>{closing ? 'Indicative proceeds' : 'Indicative cost'}</dt><dd>{rupee(total)}</dd></div></dl>
    {filled && <p className="state positive" role="status">Paper fill: {f(filled.lots)} {filled.lots === 1 ? 'lot' : 'lots'} at {rupee(filled.price)} per unit.</p>}
    <form className="scenario ticket-form" onSubmit={async (event) => {
      event.preventDefault()
      if (reason || account.busy || account.loading || !account.portfolio) return
      setFilled(null)
      const trade = await account.submit(ticket.instrument_key, ticket.orderSide, size)
      if (trade) setFilled(trade)
    }}>
      <label>Whole lots<input type="number" required min="1" max={max || 1} step="1" inputMode="numeric" value={lots} onChange={(event) => { setLots(event.target.value); setFilled(null) }} /></label>
      <button className="btn primary" disabled={!!reason || account.busy || account.loading || !account.portfolio} type="submit">
        {closing ? <FiArrowDownLeft aria-hidden="true" /> : <FiArrowUpRight aria-hidden="true" />}{account.busy ? 'Checking quote…' : closing ? 'Simulate close' : 'Simulate buy'}
      </button>
    </form>
    {reason && <p className="model-note" role="status">{reason}</p>}
    <p className="model-note">The server rechecks the market before filling. Your simulated fill may differ from this preview.</p>
    {(time(live?.last_trade_at) || time(live?.quote_as_of)) && <p className="meta">{[time(live?.last_trade_at) && `Last option trade: ${time(live.last_trade_at)}`, time(live?.quote_as_of) && `Quote snapshot: ${time(live.quote_as_of)}`].filter(Boolean).join(' · ')}</p>}
  </div>
}
