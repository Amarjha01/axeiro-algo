import { useEffect, useRef, useState } from 'react'
import { FiActivity, FiPlay } from 'react-icons/fi'

const number = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 3 })
const format = (n) => Number.isFinite(n) ? number.format(n) : '—'
const field = (n, unit) => Number.isFinite(n) ? format(n) + unit : '—'
const clock = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', hour: 'numeric', minute: '2-digit', hour12: false })
const time = (stamp) => stamp ? clock.format(new Date(stamp)) : '—'
const pilots = [
  { symbol: 'NIFTY 50', instrument_key: 'NSE_INDEX|Nifty 50' },
  { symbol: 'BHARTIARTL', instrument_key: 'NSE_EQ|INE397D01024' },
]

function Replay({ row }) {
  const bars = row.replay
  const values = [...bars.flatMap((b) => [b.low, b.high]), row.level, row.stop, row.target, row.entry, row.exit, row.confirmation_level].filter(Number.isFinite)
  const min = Math.min(...values), max = Math.max(...values)
  const span = max - min || 1
  const x = (i) => 28 + (i + .5) * 625 / bars.length
  const y = (price) => 163 - 138 * (price - min) / span
  const confirmedBar = new Date(Date.parse(row.at)-300000).getTime()
  const buildingBar = Date.parse(row.setup_id.slice(0,row.setup_id.lastIndexOf(':')))
  const marks = [[buildingBar,'B','Setup building'], [confirmedBar,'C','Confirmation'], [Date.parse(row.entry_at),'I','Entry'], [Date.parse(row.exit_bar_at),'X','Exit']]
  return <div className="lab-replay">
    <p><strong>{row.direction} · {row.entry_at.slice(0,10)} · {row.reason}</strong> · {format(row.net_r)}R net</p>
    <svg viewBox="0 0 755 205" role="img" aria-label="Replay of the selected trade, showing price candles, prior level, stop and target">
      {[[row.level,'Prior level','reference'],[row.confirmation_level,'Structure','reference'],[row.stop,'Stop','negative'],[row.target,'Target','positive']].filter(([price])=>Number.isFinite(price)).map(([price,label,color])=>
        <g key={label} className={color}><line x1="28" x2="665" y1={y(price)} y2={y(price)} stroke="currentColor" strokeDasharray="5 5" opacity=".55"/><text x="674" y={y(price)+4} fill="currentColor" fontSize="10">{label} {format(price)}</text></g>
      )}
      {bars.map((bar, i) => {
        const col = bar.close >= bar.open ? '#57d9b4' : '#fa92a5'
        const width = Math.min(12, 350/bars.length)
        return <g key={bar.date} stroke={col} fill={col}>
          <line x1={x(i)} x2={x(i)} y1={y(bar.low)} y2={y(bar.high)}/>
          <rect x={x(i)-width/2} y={Math.min(y(bar.open),y(bar.close))} width={width} height={Math.max(1,Math.abs(y(bar.open)-y(bar.close)))}/>
        </g>
      })}
      {bars.map((bar, i) => {
        const found=marks.filter(([stamp])=>stamp===Date.parse(bar.date))
        return found.length ? <text key={bar.date} x={x(i)} y="186" textAnchor="middle" fill="#d9dbff" fontSize="10"><title>{found.map(m=>m[2]).join(', ')}</title>{found.map(m=>m[1]).join('/')}</text> : null
      })}
    </svg>
    <p className="model-note">Same trade: {field(row.gross_r,'R')} gross minus {field(row.cost_r,'R')} in costs = {field(row.net_r,'R')} net.</p>
    <p className="model-note">B = setup building · C = confirmation · I = entry · X = exit (bar start) · times in IST</p>
    <dl className="metrics lab-trade-metrics">
      {[['Prior level',row.level],['Entry',row.entry],['Stop',row.stop],['Target',row.target],['Exit',row.exit],['Stop distance',row.risk_points],['Gross points',row.gross_points],['Cost points',row.cost_points],['Net points',row.net_points]].map(([label,value])=><div key={label}><dt>{label}</dt><dd>{format(value)}</dd></div>)}
    </dl>
  </div>
}

function Results({ result, run }) {
  const [trial,setTrial] = useState('')
  const rows=Object.entries(result.samples)
  return <div className="lab-results">
    <div className="lab-verdict"><strong>Confirmed support/resistance replay</strong>
      <small>{run.symbol} · {result.calendar_days_requested} calendar days · {result.cost_bps_per_side} bps per side · ending {result.requested_end_date}</small>
      <small>{result.data_quality.complete_sessions} complete sessions · {result.data_quality.partial_sessions_excluded} partial excluded · fixed 1.5R target, no optimization</small>
    </div>
    <div className="table-scroll" aria-label="Backtest results" role="region" tabIndex={0}><table>
      <thead><tr>{['Sample','Setups building','Confirmed','Trades','Gross R','Costs (R)','Net R','Avg. net R','Drawdown','Win rate'].map(label=><th scope="col" key={label}>{label}</th>)}</tr></thead>
      <tbody>{rows.map(([key,m])=><tr key={key}><th scope="row">{key==='recent'?'Latest 15 sessions':'Earlier sessions'} <small>{m.from} to {m.to}</small></th><td>{m.building}</td><td>{m.confirmed}</td><td>{m.trades}</td><td>{format(m.gross_r)}</td><td>{format(m.cost_r)}</td><td>{format(m.net_r)}</td><td>{format(m.avg_r)}</td><td>{field(m.drawdown_r,'R')}</td><td>{field(m.win_pct,'%')}</td></tr>)}</tbody>
    </table></div>
    <p className="model-note">Not all setups confirm or produce a simulated entry. Gross, costs and net use identical trades. R is initial stop distance, not cash P&amp;L. No historical option-contract fills.</p>
    <h3>Replay a trade</h3>
    {result.trades.length ? <><label>Trade<select value={trial} onChange={e=>setTrial(e.target.value)}>
      <option value="">Choose a timestamp</option>{result.trades.map((t,i)=><option key={i} value={i}>{t.entry_at.slice(0,10)} {time(t.entry_at)} IST · {t.direction} · {format(t.net_r)}R</option>)}
    </select></label>{trial!==''&&<Replay row={result.trades[Number(trial)]}/>}</> : <p className="state">No confirmed setups produced fills in this run.</p>}
    <p className="meta">{result.source} · {result.execution_model}</p>
  </div>
}

export default function StrategyLab({ instrument }) {
  const instruments = [instrument, ...pilots].filter(Boolean).filter((v,i,list)=>list.findIndex(x=>x.instrument_key===v.instrument_key)===i)
  const [key,setKey] = useState(instruments[0].instrument_key)
  const [days,setDays] = useState('180')
  const [cost,setCost] = useState('4')
  const [end,setEnd] = useState('')
  const [result,setResult] = useState(null)
  const [loading,setLoading] = useState(false)
  const [lastRun,setLastRun] = useState(null)
  const inputsChanged = lastRun && (lastRun.key !== key || lastRun.days !== days || lastRun.cost !== cost || lastRun.end !== end)
  const active = useRef(null)
  useEffect(()=>()=>active.current?.abort(),[])
  const run = async (event) => {
    event.preventDefault()
    if (loading) return
    active.current?.abort()
    const request = new AbortController()
    active.current = request
    const timer = window.setTimeout(()=>request.abort('timeout'),120000)
    setLoading(true)
    setResult(null)
    setLastRun({key,days,cost,end,symbol:instruments.find(x=>x.instrument_key===key)?.symbol || key})
    try {
      const params = new URLSearchParams({ instrument_key:key, days, cost_bps:cost, ...(end&&{end_date:end}) })
      const response = await fetch('/api/backtest/levels?'+params,{signal:request.signal})
      if (!response.ok) throw new Error('Could not run the backtest.')
      setResult(await response.json())
    } catch {
      if (!request.signal.aborted || request.signal.reason==='timeout') setResult({message:'The backtest could not finish. Check your server and try again.'})
    } finally {
      clearTimeout(timer)
      if (!request.signal.aborted || request.signal.reason==='timeout') setLoading(false)
    }
  }
  return <section className="panel strategy-lab" id="strategy-lab" aria-labelledby="strategy-lab-title">
    <div className="panel-head"><h2 id="strategy-lab-title"><span className="panel-icon"><FiActivity aria-hidden="true"/></span>Support / resistance backtest</h2><span className="pill">Underlying-price replay</span></div>
    <p className="panel-note">Shares the live monitor’s rules. Use prior session highs/lows and confirmed 15-minute swing levels. A closed 5-minute rejection starts a setup; a later close past the rejection candle confirms it within three bars. A break of the rejection extreme first invalidates it. The replay enters at the next bar open, not on the confirmation candle.</p>
    <form className="lab-form" onSubmit={run}>
      <label>Instrument<select disabled={loading} value={key} onChange={e=>setKey(e.target.value)}>{instruments.map(x=><option key={x.instrument_key} value={x.instrument_key}>{x.symbol}</option>)}</select></label>
      <label>Calendar days<select disabled={loading} value={days} onChange={e=>setDays(e.target.value)}>{[140,180,240].map(d=><option key={d}>{d}</option>)}</select></label>
      <label>Costs per side (bps)<input disabled={loading} required type="number" min="0" max="100" step=".1" value={cost} onChange={e=>setCost(e.target.value)}/></label>
      <label>End date (optional)<input disabled={loading} type="date" value={end} onChange={e=>setEnd(e.target.value)}/></label>
      <button className="btn primary" disabled={loading} type="submit"><FiPlay aria-hidden="true"/>{loading?'Running…':'Run backtest'}</button>
    </form>
    {loading&&<p className="state" role="status">Loading historical candles and replaying confirmed setups. This may take a minute.</p>}
    {!inputsChanged && result?.message&&<p className="state" role="status">{result.message} {result.data_quality&&`Found ${result.data_quality.complete_sessions} complete sessions.`}</p>}
    {result && inputsChanged && <p className="state" role="status">Settings changed. Run backtest to see results for the new settings.</p>}
    {!inputsChanged && result?.status==='ok'&&<Results result={result} run={lastRun}/>}
  </section>
}
