import { useEffect, useRef, useState } from 'react'
import { FiActivity, FiPlay } from 'react-icons/fi'

const names = { smc: 'SMC sweep → shift → retest', bounce: 'Plain level bounce' }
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
  const values = [...bars.flatMap((b) => [b.low, b.high]), row.reference, row.stop, row.target, row.entry, row.exit, row.structure].filter(Number.isFinite)
  const min = Math.min(...values), max = Math.max(...values)
  const span = max - min || 1
  const x = (i) => 28 + (i + .5) * 625 / bars.length
  const y = (price) => 163 - 138 * (price - min) / span
  const marks = [[row.sweep_at,'S','Sweep'], [row.shift_at,'M','Structure shift'], [row.signal_at,'C','Confirmation'], [row.entry_at,'I','Entry'], [row.exit_bar_at,'X','Exit']]
  return <div className="lab-replay">
    <p><strong>{row.side} · {row.signal_at.slice(0,10)} · {row.reason}</strong> · {format(row.net_r)}R net</p>
    <svg viewBox="0 0 755 205" role="img" aria-label="Replay of the selected trade, showing price candles, prior level, stop and target">
      {[[row.reference,'Prior level','reference'],[row.structure,'Structure','reference'],[row.stop,'Stop','negative'],[row.target,'Target','positive']].filter(([price])=>Number.isFinite(price)).map(([price,label,color])=>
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
        const found=marks.filter(([stamp])=>stamp===bar.date)
        return found.length ? <text key={bar.date} x={x(i)} y="186" textAnchor="middle" fill="#d9dbff" fontSize="10"><title>{found.map(m=>m[2]).join(', ')}</title>{found.map(m=>m[1]).join('/')}</text> : null
      })}
    </svg>
    <p className="model-note">Same trade: {field(row.gross_r,'R')} gross minus {field(row.cost_r,'R')} in costs = {field(row.net_r,'R')} net.</p>
    <p className="model-note">S = sweep · M = shift · C = confirmation (bar start) · I = entry · X = exit (bar start) · times in IST</p>
    <dl className="metrics lab-trade-metrics">
      {[['Prior level',row.reference],['Entry',row.entry],['Stop',row.stop],['Target',row.target],['Exit',row.exit],['Stop distance',row.risk_points],['Gross points',row.gross_points],['Cost points',row.cost_points],['Net points',row.net_points]].map(([label,value])=><div key={label}><dt>{label}</dt><dd>{format(value)}</dd></div>)}
    </dl>
  </div>
}

function Results({ result, run }) {
  const [setup,setSetup] = useState('smc')
  const [trade,setTrade] = useState(null)
  const selected = result.strategies[setup]
  const data = result.data_quality
  const headline = result.passed ? `${names[result.passed]} passed this run’s checks` : 'No setup passed this run’s checks'
  return <div className="lab-results">
    <div className="lab-verdict"><strong>{headline}</strong>
      <small>{result.validation_leader ? `Validation leader: ${names[result.validation_leader]}` : 'Neither setup met the validation threshold.'}</small>
      <small>Applied settings: {run.symbol} · {result.calendar_days_requested} calendar days · {result.cost_bps_per_side} bps per side · ending {result.requested_end_date}</small>
      <small>{data.complete_sessions} complete sessions · {data.partial_sessions_excluded} partial sessions excluded · {data.first_session} to {data.last_session}</small>
    </div>
    <div className="table-scroll" role="region" aria-label="Setup comparison" tabIndex={0}><table>
      <thead><tr>{['Setup','Sample','Trades','Gross R','Costs (R)','Net R','Avg. net R','Max drawdown (net)','Win rate (net)'].map(label=><th key={label} scope="col">{label}</th>)}</tr></thead>
      <tbody>{Object.entries(result.strategies).flatMap(([key,value])=>['validation','holdout'].map(phase=>{
        const m=value[phase]
        return <tr key={key+phase}><th scope="row">{names[key]}</th><td>{phase==='holdout'?'Final holdout':'Walk-forward validation'}</td><td>{m.trades}</td><td>{format(m.gross_r)}</td><td>{format(m.cost_r)}</td><td>{format(m.net_r)}</td><td className={m.avg_r>0?'positive':m.avg_r<0?'negative':''}>{format(m.avg_r)}</td><td>{format(m.drawdown_r)}R</td><td>{m.win_pct==null?'—':format(m.win_pct)+'%'}</td></tr>
      }))}</tbody>
    </table></div>
    <p className="model-note">Gross R, costs and net R are calculated on the exact same trades. R is the original stop distance, not cash P&amp;L. Changing costs and rerunning can change the target chosen in training. {result.ranking_rule}</p>
    <div className="timeframes lab-toggle" aria-label="Replay setup">{Object.entries(names).map(([key,label])=>
      <button className="btn secondary compact" type="button" aria-pressed={setup===key} key={key} onClick={()=>{setSetup(key);setTrade(null)}}>{label}</button>
    )}</div>
    <div className="lab-details">
      <details><summary>Performance by market context (validation only)</summary>
        <ul>{Object.entries(selected.regimes).map(([label,m])=><li key={label}>{label}: {m.trades} trades · {format(m.avg_r)}R average</li>)}</ul>
      </details>
      <details><summary>See walk-forward windows and target choices</summary>
        <ul>{selected.folds.map(f=><li key={f.from}>{f.phase === 'holdout' ? 'Holdout' : 'Validation'} {f.from} to {f.to}: {f.trades} trades · {format(f.net_r)}R net · {f.target_multiple}R target{f.training_fallback?' (not enough training trades to tune)':''}. Trained {f.train_from} to {f.train_to}.</li>)}</ul>
      </details>
    </div>
    <h3>Trade replay</h3>
    {selected.trades.length ? <>
      <label>Choose a trade <select value={trade??''} onChange={e=>setTrade(e.target.value===''?null:Number(e.target.value))}>
        <option value="">Select a historical trade</option>{selected.trades.map((t,i)=><option key={i} value={i}>{t.entry_at.slice(0,10)} {time(t.entry_at)} · {t.side} · {t.phase} · {format(t.net_r)}R</option>)}
      </select></label>
      {trade!==null && <Replay row={selected.trades[trade]}/>}
    </> : <p className="state">No trades qualified for this setup in the test periods.</p>}
    <p className="meta">{result.source} · {result.cost_bps_per_side} bps per side · previous regular-session high/low for both setups</p>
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
      const response = await fetch('/api/backtest/compare?'+params,{signal:request.signal})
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
    <div className="panel-head"><h2 id="strategy-lab-title"><span className="panel-icon"><FiActivity aria-hidden="true"/></span>Strategy Lab</h2><span className="pill">Underlying-price replay</span></div>
    <p className="panel-note">Does waiting for an SMC structure shift and retest improve a plain bounce at the prior session’s high or low? Compare them on completed data. No option premium simulation or live orders.</p>
    <form className="lab-form" onSubmit={run}>
      <label>Instrument<select disabled={loading} value={key} onChange={e=>setKey(e.target.value)}>{instruments.map(x=><option key={x.instrument_key} value={x.instrument_key}>{x.symbol}</option>)}</select></label>
      <label>Calendar days<select disabled={loading} value={days} onChange={e=>setDays(e.target.value)}>{[140,180,240].map(d=><option key={d}>{d}</option>)}</select></label>
      <label>Costs per side (bps)<input disabled={loading} required type="number" min="0" max="100" step=".1" value={cost} onChange={e=>setCost(e.target.value)}/></label>
      <label>End date (optional)<input disabled={loading} type="date" value={end} onChange={e=>setEnd(e.target.value)}/></label>
      <button className="btn primary" disabled={loading} type="submit"><FiPlay aria-hidden="true"/>{loading?'Running…':'Run comparison'}</button>
    </form>
    {loading&&<p className="state" role="status">Loading historical candles and replaying both setups. This may take a minute.</p>}
    {!inputsChanged && result?.message&&<p className="state" role="status">{result.message} {result.data_quality&&`Found ${result.data_quality.complete_sessions} complete sessions.`}</p>}
    {result && inputsChanged && <p className="state" role="status">Settings changed. Run comparison to see results for the new settings.</p>}
    {!inputsChanged && result?.status==='ok'&&<Results result={result} run={lastRun}/>}
  </section>
}
