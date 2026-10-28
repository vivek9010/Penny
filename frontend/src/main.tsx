import React, { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { ArrowUpRight, Check, CircleDollarSign, LayoutDashboard, List, Settings, Sparkles, Target, Wallet } from 'lucide-react';
import './style.css';

type Health = {status: string; database: string};
const steps = ['Project foundation', 'Expense management', 'CSV import', 'AI categorization', 'Charts & budgets', 'Testing & deployment'];
function App() {
  const [page,setPage] = useState('Overview');
  const [health,setHealth] = useState<Health|null>(null);
  const [checking,setChecking] = useState(true);
  async function checkHealth() {
    setChecking(true);
    try { const response = await fetch('/api/health', {signal: AbortSignal.timeout(5000)}); if (!response.ok) throw new Error(); setHealth(await response.json()); }
    catch { setHealth(null); } finally { setChecking(false); }
  }
  useEffect(()=>{ void checkHealth(); },[]);
  return <div className="shell">
    <aside><a className="brand" href="#" onClick={()=>setPage('Overview')}><span className="brand-icon"><Wallet size={24}/></span> penny<span className="dot">.</span></a>
      <div className="workspace"><span className="avatar">P</span><div>Personal workspace<small>Make room for what matters</small></div></div>
      <p className="nav-label">WORKSPACE</p><nav>{[[LayoutDashboard,'Overview'],[List,'Transactions'],[Target,'Budgets'],[Settings,'Setup']].map(([Icon,label])=> {const NavIcon=Icon as typeof Wallet; return <button key={String(label)} className={page===label?'active':''} onClick={()=>setPage(String(label))}><NavIcon size={19}/>{String(label)}{page===label&&<span className="nav-dot"/>}</button>})}</nav>
      <div className="sidebar-note"><Sparkles size={20}/><strong>A little clarity goes a long way.</strong><p>Your space to understand spending and build better habits.</p><span>BUILT ONE STEP AT A TIME</span></div>
      <div className="profile"><span className="avatar">Y</span><div>Your workspace<small>Local development</small></div><span className="online"/></div>
    </aside>
    <main><header><span>Workspace <span className="slash">/</span> {page}</span><span className="local"><span className="online"/> Local workspace</span></header>
      <div className="content"><div className="heading"><div><p className="eyebrow">A FRESH START</p><h1>{page==='Overview'?'Your money, a little clearer.':page}</h1><p className="subtitle">{page==='Overview'?'A home for your expenses. Let’s build it thoughtfully.':'Your expense tracker is taking shape, one milestone at a time.'}</p></div><span className="phase">Step 01 <span>/ 06</span></span></div>
      {page==='Overview'?<>
        <section className="hero"><div><span className="pill">YOUR FOUNDATION IS HERE</span><h2>Good habits start<br/>with a clear picture.</h2><p>We’re setting up the essentials for tracking expenses,<br className="desktop"/> understanding patterns, and spending with intention.</p><button onClick={()=>setPage('Setup')}>Explore your setup <ArrowUpRight size={17}/></button></div><div className="hero-art" aria-hidden="true"><div className="orbit"/><div className="receipt"><span className="receipt-mark"><Check size={25}/></span><strong>A little more clarity</strong><span>Every expense has a place.</span><div className="receipt-line"/><div className="receipt-line short"/><div className="receipt-bottom"><span>Fresh start</span><Check size={16}/></div></div><span className="floating"><Sparkles size={20}/></span></div></section>
        <div className="metrics">{[['Total spent','—','Your expenses will appear here',CircleDollarSign],['Monthly budget','Not set','Plan your spending in step 5',Target],['Transactions','0','Ready for your first expense',List]].map(([title,value,note,Icon])=>{const MetricIcon=Icon as typeof Wallet; return <section className="metric" key={String(title)}><div><span>{String(title)}</span><MetricIcon size={19}/></div><strong>{String(value)}</strong><small>{String(note)}</small></section>})}</div>
        <div className="lower"><section className="panel"><div className="panel-title"><h3>Your spending story</h3><span>Not started</span></div><div className="empty"><span className="empty-icon"><LayoutDashboard size={26}/></span><h3>A clean slate. A clear direction.</h3><p>Once expense tracking is connected, your category<br className="desktop"/> breakdown and spending trends will live here.</p><span className="next">NEXT UP · EXPENSE MANAGEMENT</span></div></section><section className="panel roadmap"><div className="panel-title"><h3>The build roadmap</h3><span>1 of 6</span></div>{steps.map((step,i)=><div className="step" key={step}><span className={i===0?'step-number current':'step-number'}>{i===0?<Check size={14}/>:String(i+1).padStart(2,'0')}</span><div>{step}{i===0&&<small>Scaffold ready · database pending</small>}</div>{i===0&&<span className="tiny-dot"/>}</div>)}</section></div>
      </>:page==='Setup'?<section className="panel setup"><h2>Your project foundation</h2><p>React + TypeScript interface, FastAPI service, and PostgreSQL configuration.</p><div className="status-row"><span>Frontend</span><strong>Running</strong></div><div className="status-row"><span>Backend API</span><strong>{checking?'Checking…':health?'Connected':'Not reachable'}</strong></div><div className="status-row"><span>PostgreSQL</span><strong>{checking?'Checking…':health?.database==='connected'?'Connected':health?.database==='not_configured'?'Not configured':health?.database==='unavailable'?'Unavailable':'Not checked'}</strong></div><button className="primary" disabled={checking} onClick={()=>void checkHealth()}>Refresh connection status</button><p className="setup-note">Database setup instructions are included in README.md. AI and transaction editing arrive in later milestones.</p></section>:<section className="panel empty feature-empty"><span className="empty-icon">{page==='Transactions'?<List size={28}/>:<Target size={28}/>}</span><h2>{page==='Transactions'?'Your transactions will live here.':'Give every category a plan.'}</h2><p>{page==='Transactions'?'Adding, editing, and storing expenses is our next milestone.':'Category budgets and progress tracking are planned for step 5.'}</p><button className="primary" onClick={()=>setPage('Overview')}>Back to overview</button></section>}
      <footer><span>penny. <span>Small steps. Better money habits.</span></span><span>Foundation preview · No financial data stored</span></footer></div>
    </main></div>;
}
createRoot(document.getElementById('root')!).render(<React.StrictMode><App/></React.StrictMode>);
