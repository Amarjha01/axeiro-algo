import { useEffect, useState } from 'react'
import { FiBell, FiPlus, FiX } from 'react-icons/fi'

const ist = new Intl.DateTimeFormat('en-IN',{timeZone:'Asia/Kolkata',dateStyle:'medium',timeStyle:'short'})
const time = (s) => s ? ist.format(new Date(s))+' IST' : '—'
const value = (n) => new Intl.NumberFormat('en-IN',{maximumFractionDigits:2}).format(n)
const permission = () => 'Notification' in window ? Notification.permission : 'unsupported'
const lastNotified = 'axeiro-last-setup-desktop-v1'

function deliver(event) {
  const age=Date.now()-Date.parse(event.at)
  if (event.stage!=='building' || age< -5000 || age>150000 || permission()!=='granted') return
  try {
    if (Number(localStorage.getItem(lastNotified) || 0)>=event.id) return
    localStorage.setItem(lastNotified,String(event.id))
    const relation=event.direction==='support'?'above':'below'
    const note=new Notification(event.symbol+' · '+event.direction+' setup building',{
      body:'Level '+value(event.level)+' · waiting for a 5m close '+relation+' '+value(event.confirmation_level)+'. Not confirmed.',
      tag:'axeiro-setup-'+event.id,
    })
    note.onclick=()=>{window.focus();document.getElementById('setup-watch')?.scrollIntoView()}
  } catch { /* The signal remains in the persisted in-app alert feed. */ }
}

export default function Watchlist({instrument}) {
  const [data,setData]=useState(null)
  const [error,setError]=useState('')
  const [saving,setSaving]=useState(false)
  const [notifications,setNotifications]=useState(permission)
  const [stream,setStream]=useState('connecting')
  const [events,setEvents]=useState([])
  useEffect(()=>{
    const controller=new AbortController()
    let source, refreshBusy=false
    const refresh=async ()=>{
      if(refreshBusy)return
      refreshBusy=true
      try{
        const response=await fetch('/api/watch',{signal:controller.signal,cache:'no-store'})
        if(!response.ok)throw new Error('Watchlist status unavailable.')
        const snapshot=await response.json()
        if(controller.signal.aborted)return
        setData(snapshot)
        setEvents(previous=>[...new Map([...previous,...snapshot.events].map(e=>[e.id,e])).values()].sort((a,b)=>a.id-b.id).slice(-40))
        if(!source && window.EventSource){
          const after=snapshot.events.at(-1)?.id || 0
          source=new EventSource('/api/watch/stream?after='+after)
          source.onopen=()=>setStream('connected')
          source.onerror=()=>setStream('reconnecting')
          source.onmessage=message=>{
            let row
            try{row=JSON.parse(message.data)}catch{return}
            setEvents(previous=>previous.some(x=>x.id===row.id)?previous:[...previous,row].sort((a,b)=>a.id-b.id).slice(-40))
            deliver(row)
          }
        }
        if(!window.EventSource)setStream('unsupported')
      }catch{
        if(!controller.signal.aborted){setData(null);setStream('unavailable')}
      }finally{refreshBusy=false}
    }
    void refresh()
    const timer=window.setInterval(refresh,8000)
    return ()=>{controller.abort();source?.close();clearInterval(timer)}
  },[])
  const keys=data?.instruments.map(i=>i.instrument_key)??[]
  const addable=instrument?.instrument_key?.startsWith('NSE_EQ|') && !keys.includes(instrument.instrument_key)
  const save=async (enabled,next)=>{
    setSaving(true);setError('')
    try{
      const response=await fetch('/api/watch',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled,keys:next})})
      const reply=await response.json()
      if(!response.ok)throw new Error(typeof reply.detail==='string'?reply.detail:'Could not update the watchlist.')
      setData(old=>({...old,...reply}))
    }catch(e){setError(e.message)}finally{setSaving(false)}
  }
  return <section className="panel setup-watch" id="setup-watch" aria-labelledby="setup-watch-title">
    <div className="panel-head"><h2 id="setup-watch-title"><span className="panel-icon"><FiBell aria-hidden="true"/></span>Live setup watchlist</h2><span className="pill">{data?.enabled?'Monitor on':'Monitor off'}</span></div>
    <p className="panel-note">Only a fresh 5-minute rejection at a known support or resistance level triggers a desktop alert. The log shows what happened next. No orders are placed.</p>
    <div className="watch-actions">
      <button type="button" className="btn secondary compact" disabled={!data||saving} onClick={()=>save(!data.enabled,keys)}>{data?.enabled?'Pause monitor':'Resume monitor'}</button>
      <button type="button" className="btn secondary compact" disabled={!data||saving||keys.length>=5||!addable} onClick={()=>save(data.enabled,[...keys,instrument.instrument_key])}><FiPlus/> {addable?'Add '+instrument.symbol:'Add selected stock'}</button>
      <button type="button" className="btn primary compact" disabled={notifications!=='default'} onClick={async()=>{try{setNotifications(await Notification.requestPermission())}catch{setNotifications('unsupported')}}}>
        {notifications==='granted'?'Desktop alerts on':notifications==='denied'?'Alerts blocked in browser':notifications==='unsupported'?'Desktop alerts unavailable':'Enable desktop alerts'}
      </button>
    </div>
    <p className="model-note">Keep the Python server and this tab running. Alerts can show while you work in another tab or app. Closing this tab stops desktop alerts; the running server still logs setups. To change your five, remove one and select a replacement using stock search.</p>
    {error&&<p className="state" role="alert">{error}</p>}
    {!data&&<p className="state" role="status">Waiting for the watchlist server…</p>}
    {!!data&&<>
      <p className="watch-health"><strong>{data.health?.status || 'Checking market'}</strong> · Last check {time(data.health?.checked_at)} · Desktop feed {stream}</p>
      <ul className="watch-symbols">{data.instruments.map(item=>{
        const health=data.health?.instruments?.[item.instrument_key]
        return <li key={item.instrument_key}>
          <span><strong>{item.symbol}</strong><small>{health?.status??(data.enabled?'Waiting for market scan':'Paused')}{health?.last_candle_close?' · '+time(health.last_candle_close):''}</small></span>
          <button type="button" className="btn secondary compact" disabled={saving} aria-label={'Remove '+item.symbol} onClick={()=>save(data.enabled,keys.filter(k=>k!==item.instrument_key))}><FiX/></button>
        </li>
      })}</ul>
      <h3>Setup log</h3>
      {events.length ? <div className="table-scroll" aria-label="Recent setup log" role="region" tabIndex={0}><table>
        <thead><tr>{['Candle closed','Symbol','Zone','Stage','Confirmation','Invalidation'].map(label=><th key={label}>{label}</th>)}</tr></thead>
        <tbody>{events.slice(-12).reverse().map(e=><tr key={e.id}><td>{time(e.at)}</td><th scope="row">{e.symbol}</th><td>{e.direction} {value(e.level)}</td><td><strong>{e.stage}</strong></td><td>5m close {e.direction==='support'?'above':'below'} {value(e.confirmation_level)}</td><td>{value(e.invalidation)}</td></tr>)}</tbody>
      </table></div> : <p className="state">No setups logged yet. A quiet log does not mean the feed is active; check the status above.</p>}
    </>}
  </section>
}
