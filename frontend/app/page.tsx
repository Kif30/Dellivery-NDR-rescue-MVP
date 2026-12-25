'use client';
import { useEffect, useMemo, useState } from 'react';
const API = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000';
type Conv = { id:string; awb:string; language:string; reason:string; state:string; human_takeover:number; outcome:any; };
type Detail = Conv & { messages:{sender:string;text:string;created_at:string}[]; timeline:{event_type:string;created_at:string;details:any}[] };
export default function Home() {
  const [rows,setRows] = useState<Conv[]>([]), [selected,setSelected] = useState(''), [detail,setDetail] = useState<Detail|null>(null);
  const [metrics,setMetrics] = useState<any>({}), [filter,setFilter] = useState('all'), [reply,setReply] = useState(''), [busy,setBusy] = useState(false), [error,setError] = useState('');
  async function refresh(){ try { const [a,b]=await Promise.all([fetch(`${API}/api/conversations`),fetch(`${API}/api/metrics`)]); if(!a.ok||!b.ok) throw new Error('Backend unavailable'); setRows(await a.json()); setMetrics(await b.json()); } catch(e:any){setError(e.message);} }
  async function open(id:string){ setSelected(id); const r=await fetch(`${API}/api/conversations/${id}`); if(r.ok)setDetail(await r.json()); }
  useEffect(()=>{refresh(); const timer=setInterval(refresh,5000); return ()=>clearInterval(timer);},[]);
  useEffect(()=>{if(selected){const timer=setInterval(()=>open(selected),4000);return ()=>clearInterval(timer);}},[selected]);
  const visible=useMemo(()=>rows.filter(x=>filter==='all'||x.state===filter),[rows,filter]);
  async function send(){if(!reply.trim()||!selected)return;setBusy(true);setError('');try{const r=await fetch(`${API}/api/conversations/${selected}/messages`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:reply})});if(!r.ok)throw new Error(await r.text());setReply('');await open(selected);await refresh();}catch(e:any){setError(e.message)}finally{setBusy(false)}}
  async function takeover(enabled:boolean){if(!selected)return;await fetch(`${API}/api/conversations/${selected}/takeover`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled})});await open(selected);await refresh();}
  return <main className="shell">
    <header><div><div className="eyebrow">DELLIVERY · OPERATIONS</div><h1>NDR Rescue Console</h1><p>Monitor failed deliveries, customer conversations and recovery outcomes.</p></div><button onClick={refresh}>Refresh data ↻</button></header>
    {error&&<div className="error">{error} — start the FastAPI backend on port 8000.</div>}
    <section className="metrics">
      <Metric label="Contacted" value={metrics.contacted??0}/><Metric label="Resolved" value={metrics.resolved??0}/><Metric label="Rescue rate" value={`${metrics.rescued_percent??0}%`}/><Metric label="Open conversations" value={rows.filter(x=>!['resolved','refused','opted_out'].includes(x.state)).length}/>
    </section>
    <section className="workspace">
      <aside className="panel list"><div className="panelhead"><h2>Conversations</h2><select value={filter} onChange={e=>setFilter(e.target.value)}><option value="all">All statuses</option><option value="started">Started</option><option value="awaiting_slot">Awaiting slot</option><option value="resolved">Resolved</option><option value="needs_human">Needs human</option></select></div>
        {visible.map(c=><button className={`item ${selected===c.id?'active':''}`} key={c.id} onClick={()=>open(c.id)}><div className="itemtop"><b>{c.awb}</b><span className="pill">{c.state.replaceAll('_',' ')}</span></div><div className="muted">{c.reason} · {c.language}</div></button>)}{visible.length===0&&<div className="empty">No conversations yet. Start one using the evaluation endpoint.</div>}
      </aside>
      <section className="panel detail"><div className="panelhead"><div><h2>{detail?detail.awb:'Conversation detail'}</h2><div className="muted">{detail?`${detail.reason} · ${detail.language}`:'Select a shipment to inspect its conversation.'}</div></div>{detail&&<button className="secondary" onClick={()=>takeover(!detail.human_takeover)}>{detail.human_takeover?'Resume automation':'Take over'}</button>}</div>
        {detail?<><div className="chat">{detail.messages.map((m,i)=><div key={i} className={`bubble ${m.sender}`}><small>{m.sender}</small><div>{m.text}</div><time>{new Date(m.created_at).toLocaleString()}</time></div>)}</div><div className="composer"><input value={reply} onChange={e=>setReply(e.target.value)} placeholder="Send a human reply…" onKeyDown={e=>e.key==='Enter'&&send()}/><button disabled={busy||!reply.trim()} onClick={send}>Send</button></div><h3>Shipment timeline</h3><div className="timeline">{detail.timeline.map((t,i)=><div key={i}><b>{t.event_type.replaceAll('_',' ')}</b><time>{new Date(t.created_at).toLocaleString()}</time></div>)}</div></>:<div className="empty large">Select a conversation from the left.</div>}
      </section>
    </section>
    <footer>Prototype console · Verify every shipment action against the TMS before customer confirmation.</footer>
  </main>;
}
function Metric({label,value}:{label:string;value:any}){return <div className="metric"><div>{label}</div><strong>{value}</strong></div>}
