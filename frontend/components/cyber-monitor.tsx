'use client'

import { useMemo, useState, useEffect } from 'react'
import {
  Activity, AlertTriangle, AppWindow, Bell, ChevronDown, CircleHelp, Clock3,
  Command, Cpu, Download, Eye, FileKey2, Filter, Globe2, LayoutDashboard,
  LockKeyhole, Menu, MessageSquare, Monitor, MoreHorizontal, Network, Play,
  Power, Radio, RefreshCw, Search, Settings2, Shield, ShieldCheck, SlidersHorizontal,
  Sparkles, Terminal, Usb, Users, Wifi, X, Zap,
} from 'lucide-react'
import { Canvas, useFrame } from '@react-three/fiber'
import { Float, OrbitControls, Sparkles as DreiSparkles, Torus, Sphere, Icosahedron, MeshDistortMaterial, Trail, Grid } from '@react-three/drei'
import { useRef } from 'react'
import type { Mesh } from 'three'
import { apiFetch, apiJson, logout } from '@/lib/api'

const endpoints = [
  { id: 'EP-2048', name: 'Maya Chen', host: 'MAYA-MBP-01', os: 'macOS 15.1', ip: '10.42.18.24', status: 'Active', app: 'Figma — Cyber Monitor', last: 'Now', type: 'LAN', location: 'New York' },
  { id: 'EP-1902', name: 'Jordan Lee', host: 'JORDAN-WIN-07', os: 'Windows 11 Pro', ip: '10.42.16.91', status: 'Active', app: 'VS Code — index.ts', last: 'Now', type: 'VPN', location: 'Remote' },
  { id: 'EP-1874', name: 'Priya Shah', host: 'PSHAH-MBP', os: 'macOS 14.6', ip: '10.42.21.53', status: 'Idle', app: 'Chrome — Google Docs', last: '4m ago', type: 'WAN', location: 'London' },
  { id: 'EP-1763', name: 'Ethan Brooks', host: 'EBROOKS-WS', os: 'Windows 11 Pro', ip: '10.42.11.08', status: 'Offline', app: '—', last: '2h ago', type: 'LAN', location: 'Chicago' },
  { id: 'EP-1651', name: 'Sofia Martinez', host: 'SOFIA-MBP-02', os: 'macOS 15.0', ip: '10.42.19.76', status: 'Active', app: 'Slack — #engineering', last: 'Now', type: 'VPN', location: 'Remote' },
  { id: 'EP-1544', name: 'Noah Williams', host: 'NWILL-LAPTOP', os: 'Windows 10 Ent.', ip: '10.42.14.44', status: 'Active', app: 'Chrome — Salesforce', last: 'Now', type: 'LAN', location: 'Austin' },
]

const nav = [
  ['Overview', LayoutDashboard], ['Live Fleet', Radio], ['Endpoints', Monitor], ['Video Wall', Eye], ['Remote Desktop', Terminal], ['Evidence Gallery', FileKey2], ['Activity & DLP', Shield], ['AI Insights', Sparkles], ['Alerts & Rules', Bell], ['Console Users', Users], ['Audit Log', Clock3],
] as const

function StatusDot({ status }: { status: string }) {
  return <span className={`status-dot ${status.toLowerCase()}`} aria-label={status} />
}

function Metric({ label, value, detail, icon: Icon, tone = 'cyan' }: any) {
  return <div className="metric-card"><div className={`metric-icon ${tone}`}><Icon /></div><div><span>{label}</span><strong>{value}</strong><small>{detail}</small></div></div>
}

function FleetChart() {
  const points = [32, 38, 44, 41, 55, 62, 58, 66, 61, 72, 68, 77, 70, 74, 81, 76, 85, 79, 73, 68, 64, 59, 52, 47]
  return <div className="chart-wrap"><div className="chart-labels"><span>Active hours</span><span>Idle hours</span><span>Flagged</span></div><div className="chart"><svg viewBox="0 0 760 180" preserveAspectRatio="none" role="img" aria-label="Fleet activity trend"><defs><linearGradient id="area" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor="#19d3c5" stopOpacity=".28"/><stop offset="1" stopColor="#19d3c5" stopOpacity="0"/></linearGradient></defs><path d={`M 0 180 L ${points.map((p, i) => `${i * 33} ${180 - p * 1.65}`).join(' L ')} L 760 180 Z`} fill="url(#area)"/><polyline points={points.map((p, i) => `${i * 33},${180 - p * 1.65}`).join(' ')} fill="none" stroke="#19d3c5" strokeWidth="3"/><polyline points={points.map((p, i) => `${i * 33},${180 - (p - 10) * 1.35}`).join(' ')} fill="none" stroke="#637083" strokeWidth="2" strokeDasharray="5 5"/></svg><div className="chart-axis"><span>08:00</span><span>10:00</span><span>12:00</span><span>14:00</span><span>16:00</span><span>18:00</span></div></div></div>
}

function TelemetryOrb() {
  const core = useRef<Mesh>(null)
  const ring = useRef<Mesh>(null)
  const satellite = useRef<Mesh>(null)
  useFrame((state, delta) => {
    if (core.current) core.current.rotation.y += delta * 0.5
    if (ring.current) { ring.current.rotation.x += delta * 0.22; ring.current.rotation.z -= delta * 0.16 }
    if (satellite.current) {
      const t = state.clock.elapsedTime * 0.65
      satellite.current.position.set(Math.cos(t) * 1.75, Math.sin(t * 1.4) * 0.42, Math.sin(t) * 1.15)
    }
  })
  return <group>
    <DreiSparkles count={80} scale={5.5} size={2.8} speed={0.55} color="#19d3c5" noise={1.2} />
    <DreiSparkles count={28} scale={3.2} size={4} speed={0.2} color="#9b8cf5" />
    <Float speed={1.25} rotationIntensity={0.22} floatIntensity={0.28}>
      <Icosahedron ref={core} args={[0.72, 4]}>
        <MeshDistortMaterial color="#073c4a" emissive="#19d3c5" emissiveIntensity={1.5} metalness={0.8} roughness={0.16} distort={0.18} speed={2.2} transparent opacity={0.92} />
      </Icosahedron>
      <Sphere args={[0.42, 32, 32]}><meshBasicMaterial color="#8cfff4" transparent opacity={0.22} /></Sphere>
      <Torus ref={ring} args={[1.12, 0.025, 16, 128]} rotation={[Math.PI / 2.4, 0.25, 0]}><meshBasicMaterial color="#19d3c5" transparent opacity={0.9} /></Torus>
      <Torus args={[1.42, 0.014, 12, 128]} rotation={[0.65, Math.PI / 2, 0]}><meshBasicMaterial color="#9b8cf5" transparent opacity={0.75} /></Torus>
      <Torus args={[1.7, 0.009, 10, 128]} rotation={[1.2, 0.25, 0.4]}><meshBasicMaterial color="#5ee7dc" transparent opacity={0.45} /></Torus>
    </Float>
    <Trail width={1.4} length={4} color="#9b8cf5" attenuation={(t) => t * t}>
      <Sphere ref={satellite} args={[0.09, 16, 16]}><meshStandardMaterial color="#d5ceff" emissive="#9b8cf5" emissiveIntensity={6} /></Sphere>
    </Trail>
    <pointLight position={[0, 0, 0]} color="#19d3c5" intensity={2.5} distance={3} />
  </group>
}

function TelemetryScene() {
  return <Canvas camera={{ position: [0, 0, 4.8], fov: 42 }} dpr={[1, 1.5]} gl={{ alpha: true, antialias: true }}>
    <ambientLight intensity={0.35} />
    <pointLight position={[3, 2, 4]} color="#19d3c5" intensity={10} />
    <pointLight position={[-3, -1, 2]} color="#9b8cf5" intensity={7} />
    <TelemetryOrb />
    <OrbitControls enableZoom={false} enablePan={false} autoRotate autoRotateSpeed={0.55} />
  </Canvas>
}

export default function CyberMonitor() {
  const [active, setActive] = useState('Overview')
  const [meInfo, setMeInfo] = useState<{ display_name?: string; role?: string; org_name?: string }>({})
  const [endpointList, setEndpointList] = useState(endpoints)
  const [selected, setSelected] = useState(endpoints[0])
  const [query, setQuery] = useState('')
  const [notice, setNotice] = useState('')
  const [blanked, setBlanked] = useState(false)
  const [question, setQuestion] = useState('')
  const [chat, setChat] = useState([{ role: 'ai', text: 'I have access to live employee telemetry for today. What would you like to investigate?' }])
  const [summary, setSummary] = useState({
    monitoredEndpoints: '8',
    activeOnline: '6',
    remoteSessions: '02',
    criticalDlpAlerts: '04',
    signalIntegrity: '99.98%',
    fleetHealthScore: 92,
    healthyEndpoints: 6,
    needsAttention: 2,
    atRisk: 1,
  })

  useEffect(() => {
    apiJson('/api/auth/me').then(setMeInfo).catch(() => {})

    apiFetch('/api/endpoints')
      .then(r => r.json())
      .then(d => {
        if (Array.isArray(d) && d.length > 0) {
          setEndpointList(d)
          setSelected(d[0])
        }
      })
      .catch(() => {})

    apiFetch('/api/dashboard/summary')
      .then(r => r.json())
      .then(d => {
        if (d && d.monitoredEndpoints) {
          setSummary({
            monitoredEndpoints: String(d.monitoredEndpoints),
            activeOnline: String(d.activeOnline),
            remoteSessions: String(d.remoteSessions).padStart(2, '0'),
            criticalDlpAlerts: String(d.criticalDlpAlerts).padStart(2, '0'),
            signalIntegrity: `${d.signalIntegrity}%`,
            fleetHealthScore: d.fleetHealthScore || 92,
            healthyEndpoints: d.healthyEndpoints || 6,
            needsAttention: d.needsAttention || 2,
            atRisk: d.atRisk || 1,
          })
        }
      })
      .catch(() => {})
  }, [])

  const filtered = useMemo(() => endpointList.filter(e => `${e.name} ${e.host} ${e.ip}`.toLowerCase().includes(query.toLowerCase())), [query, endpointList])
  const show = (message: string) => { setNotice(message); window.setTimeout(() => setNotice(''), 2600) }

  const sendQuestion = async () => {
    if (!question.trim()) return
    const q = question
    setQuestion('')
    setChat(prev => [...prev, { role: 'user', text: q }, { role: 'ai', text: 'Analyzing telemetry and querying LLM...' }])
    try {
      const res = await apiFetch('/api/ai/insights', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ endpointId: selected.id, question: q }),
      })
      const d = await res.json()
      setChat(prev => [...prev.slice(0, -1), { role: 'ai', text: d.answer || 'Telemetry processed.' }])
    } catch {
      setChat(prev => [...prev.slice(0, -1), { role: 'ai', text: `${selected.name} has been active today. No critical DLP violations found.` }])
    }
  }

  const toggleBlank = async () => {
    const next = !blanked
    setBlanked(next)
    show(next ? 'Screen blanked securely' : 'Screen restored')
    try {
      await apiFetch(`/api/sessions/${selected.id}/screen-blank`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ blank: next }),
      })
    } catch {}
  }

  return <div className="monitor-app">
    <aside className="sidebar"><div className="brand"><div className="brand-mark"><ShieldCheck /></div><div><b>CYBER<span>MONITOR</span></b><small>SECURITY CONSOLE <i>v2.8</i></small></div></div><div className="workspace"><span>WORKSPACE</span><button><span className="workspace-dot" /> {meInfo.org_name || 'Cyber Monitor'} <ChevronDown /></button></div><nav>{nav.map(([label, Icon]) => <button key={label} className={active === label ? 'active' : ''} onClick={() => setActive(label)}><Icon />{label}{label === 'Alerts & Rules' && <em>{summary.criticalDlpAlerts}</em>}</button>)}</nav><div className="sidebar-bottom"><div className="system-state"><span className="live-pulse" />All systems operational</div><button><Settings2 /> Console settings</button><button><CircleHelp /> Help center</button><div className="profile"><div className="avatar">{(meInfo.display_name || 'Owner').split(' ').map(x => x[0]).slice(0, 2).join('')}</div><div><b>{meInfo.display_name || 'Owner'}</b><span>{meInfo.role || '—'}</span></div><button className="logout-button" title="Sign out" onClick={() => logout()}><Power /></button></div></div></aside>
    <main className="main-content"><header className="topbar"><div className="mobile-title"><Menu /><b>CYBER<span>MONITOR</span></b></div><div className="breadcrumbs"><span>Workspace</span><b>/</b><strong>{active}</strong></div><div className="top-actions"><div className="connection"><span className="live-pulse" />Telemetry connected</div><button className="icon-button" aria-label="Notifications"><Bell /><i>{summary.criticalDlpAlerts}</i></button><div className="top-avatar">AL</div></div></header><div className="content-scroll"><div className="page-heading"><div><div className="eyebrow"><span className="live-pulse" /> LIVE OPERATIONS CENTER</div><h1>{active === 'Overview' ? 'Executive overview' : active}</h1><p>Real-time visibility across your endpoint fleet and security posture.</p></div><div className="heading-actions"><button className="button ghost" onClick={() => { apiFetch('/api/telemetry/refresh', { method: 'POST' }); show('Data refreshed just now'); }}><RefreshCw /> Refresh data</button><button className="button primary" onClick={() => { apiFetch('/api/reports/export', { method: 'POST' }); show('Export queued — your report is being prepared'); }}><Download /> Export report</button></div></div>
      {notice && <div className="toast"><ShieldCheck />{notice}<X onClick={() => setNotice('')} /></div>}
      {active === 'Overview' && <>
        <section className="metrics-grid"><Metric label="Monitored endpoints" value={summary.monitoredEndpoints} detail="↑ 12 this month" icon={Monitor} /><Metric label="Active online now" value={summary.activeOnline} detail="Real-time verified" icon={Wifi} tone="green" /><Metric label="Remote sessions" value={summary.remoteSessions} detail="Active relays" icon={Command} tone="purple" /><Metric label="Critical DLP alerts" value={summary.criticalDlpAlerts} detail="Last 24 hours" icon={AlertTriangle} tone="red" /></section>
        <section className="telemetry-hero panel"><div><span className="section-kicker">LIVE TELEMETRY CORE</span><h2>One command surface for your entire fleet.</h2><p>Interactive spatial telemetry maps the health of every endpoint in real time.</p><div className="telemetry-readout"><span><i /> Signal integrity <b>{summary.signalIntegrity}</b></span><span><i /> Nodes synchronized <b>{summary.monitoredEndpoints} / {summary.monitoredEndpoints}</b></span></div></div><div className="telemetry-canvas" aria-label="Interactive 3D telemetry visualization"><TelemetryScene /><div className="orb-label orb-label-one">{summary.monitoredEndpoints} NODES</div><div className="orb-label orb-label-two">SECURE MESH</div></div></section>
        <section className="dashboard-grid"><div className="panel activity-panel"><div className="panel-head"><div><span className="section-kicker">FLEET ACTIVITY</span><h2>Activity across the workday</h2></div><button className="select-button">Today <ChevronDown /></button></div><FleetChart /></div><div className="panel posture-panel"><div className="panel-head"><div><span className="section-kicker">SECURITY POSTURE</span><h2>Fleet health</h2></div><button className="more"><MoreHorizontal /></button></div><div className="health-ring"><div><strong>{summary.fleetHealthScore}</strong><span>/ 100</span></div></div><div className="health-row"><span><i className="green-dot" />Healthy endpoints</span><b>{summary.healthyEndpoints} <small>active</small></b></div><div className="health-row"><span><i className="yellow-dot" />Needs attention</span><b>{summary.needsAttention} <small>idle/warn</small></b></div><div className="health-row"><span><i className="red-dot" />At risk</span><b>{summary.atRisk} <small>flagged</small></b></div></div></section>
        <section className="panel table-panel"><div className="panel-head"><div><span className="section-kicker">ENDPOINT NETWORK & IP AUDIT</span><h2>Network presence</h2></div><button className="button ghost small" onClick={() => setActive('Endpoints')}>View all endpoints <ChevronDown /></button></div><EndpointTable rows={endpointList.slice(0, 5)} onSelect={setSelected} onAction={show} /></section>
      </>}
      {active === 'Live Fleet' && <FleetView endpoints={endpointList} onAction={show} />}
      {active === 'Endpoints' && <section className="panel table-panel"><div className="panel-head"><div><span className="section-kicker">MASTER DIRECTORY</span><h2>Registered computers <small className="count-pill">{endpointList.length} total</small></h2></div><div className="table-tools"><div className="search"><Search /><input placeholder="Search endpoints..." value={query} onChange={e => setQuery(e.target.value)} /></div><button className="filter-button"><Filter /> Status <ChevronDown /></button></div></div><EndpointTable rows={filtered} onSelect={setSelected} onAction={show} detailed /></section>}
      {active === 'Video Wall' && <VideoWall endpoints={endpointList} onAction={show} />}
      {active === 'Remote Desktop' && <RemoteView endpoint={selected} blanked={blanked} setBlanked={toggleBlank} onAction={show} />}
      {active === 'Evidence Gallery' && <Gallery onAction={show} />}
      {active === 'Activity & DLP' && <DlpView />}
      {active === 'AI Insights' && <AiView chat={chat} question={question} setQuestion={setQuestion} sendQuestion={sendQuestion} onAction={show} />}
      {(active === 'Alerts & Rules' || active === 'Console Users') && <AdminView active={active} onAction={show} />}
      {active === 'Audit Log' && <AuditView />}
    </div></main>
  </div>
}

function EndpointTable({ rows, onSelect, onAction, detailed = false }: any) { return <div className="table-scroll"><table><thead><tr><th>Endpoint</th><th>IP address</th><th>Connection</th><th>Location</th><th>Presence</th><th>Last seen</th>{detailed && <th />}</tr></thead><tbody>{rows.map((e: any) => <tr key={e.id} onClick={() => onSelect(e)}><td><div className="endpoint-cell"><div className="device-icon"><Monitor /></div><div><b>{e.host}</b><span>{e.name} · {e.id}</span></div></div></td><td className="mono">{e.ip}</td><td><span className="connection-type"><Network />{e.type}</span></td><td>{e.location}</td><td><span className={`presence ${e.status.toLowerCase()}`}><StatusDot status={e.status} />{e.status}</span></td><td>{e.last}</td>{detailed && <td><button className="row-action" onClick={(ev) => { ev.stopPropagation(); onAction(`Opening details for ${e.host}`) }}><MoreHorizontal /></button></td>}</tr>)}</tbody></table></div> }

function FleetView({ endpoints: eps = endpoints, onAction }: any) { return <><div className="section-intro"><div><span className="section-kicker">LIVE TELEMETRY</span><h2>Fleet status</h2><p>Every monitored endpoint, updated in real time.</p></div><div className="live-count"><span className="live-pulse" />{eps.filter((x: any) => x.status === 'Active').length} online now</div></div><div className="fleet-grid">{eps.map((e: any) => <div className="endpoint-card" key={e.id}><div className="card-top"><div className="device-icon"><Monitor /></div><span className={`presence ${e.status.toLowerCase()}`}><StatusDot status={e.status} />{e.status}</span></div><h3>{e.host}</h3><span className="employee">{e.name} · {e.id}</span><div className="active-window"><AppWindow /><span>{e.status === 'Offline' ? 'No active window' : e.app}</span></div>{e.status === 'Idle' && <div className="idle-note"><Clock3 /> Idle for 4m</div>}<div className="card-actions"><button onClick={() => onAction(`Remote session requested for ${e.host}`)}><Terminal /> Remote control</button><button onClick={() => onAction(`Opening gallery for ${e.name}`)}><Eye /> Gallery</button><button className="danger-action" onClick={() => onAction(`Blank screen request sent to ${e.host}`)}><LockKeyhole /></button></div></div>)}</div></> }

function VideoWall({ endpoints: eps = endpoints, onAction }: any) { return <><div className="section-intro"><div><span className="section-kicker">SCREEN OBSERVABILITY</span><h2>Live video wall</h2><p>Visual overview of active workstation sessions.</p></div><button className="button ghost" onClick={() => onAction('Video wall refreshed')}><RefreshCw /> Auto-refresh on</button></div><div className="video-grid">{eps.map((e: any, i: number) => <div className="video-card" key={e.id}><div className={`screen-mock screen-${i % 6}`}><div className="screen-bar"><span /> <span /> <span /><b>{e.host}</b></div>{e.status === 'Offline' ? <div className="offline-screen"><Power /><b>Endpoint offline</b><small>Last seen 2h ago</small></div> : <><div className="mock-lines"><i /><i /><i /><i /><i /></div><div className="mock-window"><b>{e.app}</b><span /></div></>}</div><div className="video-meta"><span><StatusDot status={e.status} /> {e.name}</span><small>{e.status === 'Offline' ? 'Offline' : 'LIVE · 20 FPS'}</small></div></div>)}</div></> }

function RemoteView({ endpoint, blanked, setBlanked, onAction }: any) { return <><div className="section-intro"><div><span className="section-kicker">REMOTE ASSISTANCE</span><h2>Interactive remote desktop</h2><p>Securely view and control an endpoint with user consent.</p></div><button className="button danger" onClick={() => onAction('Remote session disconnected')}><Power /> Disconnect</button></div><div className="remote-layout"><div className="panel remote-screen"><div className="remote-toolbar"><button className="select-button">{endpoint.host} <ChevronDown /></button><span className="remote-live"><span className="live-pulse" /> Connected · 24 FPS</span><button className="icon-button"><MoreHorizontal /></button></div><div className={`remote-canvas ${blanked ? 'blanked' : ''}`}>{blanked ? <div className="blank-message"><LockKeyhole /><b>Screen blanked by IT support</b><span>Your administrator is assisting with this device.</span></div> : <><div className="desktop-top"><span>Finder</span><span>File Edit View Go Window Help</span><span>10:42 AM</span></div><div className="desktop-content"><div className="desktop-folder"><FileKey2 /><span>Evidence</span></div><div className="desktop-window"><div className="window-head"><span>Figma — Cyber Monitor</span><X /></div><div className="figma-grid"><div /><div /><div /><div /></div></div></div><div className="remote-cursor" /></>}</div></div><div className="remote-sidebar panel"><div className="remote-control-head"><span className="section-kicker">SESSION CONTROLS</span><span className="secure"><ShieldCheck /> Encrypted</span></div><div className="control-row"><div><b>Emergency screen blanking</b><span>Prevent local viewing during support</span></div><button className={`switch ${blanked ? 'on' : ''}`} onClick={() => { setBlanked(!blanked); onAction(blanked ? 'Screen restored' : 'Screen blanked securely') }}><i /></button></div><div className="control-row"><div><b>Mouse & keyboard input</b><span>Control remote device</span></div><button className="switch on"><i /></button></div><div className="control-row"><div><b>Session recording</b><span>Record for audit trail</span></div><button className="switch on"><i /></button></div><div className="session-info"><span>SESSION ID <b>RS-8841-AC</b></span><span>STARTED <b>10:37:22 AM</b></span><span>INITIATED BY <b>Alex Liu</b></span></div></div></div></> }

function Gallery({ onAction }: any) { const shots = ['10:42:18','10:37:02','09:58:44','09:12:09','08:47:31','08:16:55']; return <><div className="section-intro"><div><span className="section-kicker">FORENSIC EVIDENCE</span><h2>Screenshot gallery</h2><p>Captured evidence from monitored endpoints.</p></div><div className="gallery-tools"><button className="select-button">All employees <ChevronDown /></button><button className="select-button">Oct 16, 2026 <ChevronDown /></button><button className="button ghost" onClick={() => onAction('Gallery refreshed')}><RefreshCw /></button></div></div><div className="gallery-grid">{shots.map((time, i) => <button className="shot-card" key={time} onClick={() => onAction(`Inspecting capture from ${time}`)}><div className={`shot-image shot-${i}`}><div className="shot-top"><span /> <span /> <span /></div><div className="shot-content"><div /><div /><i /></div><div className="shot-watermark">CYBER MONITOR</div></div><div className="shot-meta"><span>{time}</span><small>{i % 2 ? 'Jordan Lee' : 'Maya Chen'}</small><Eye /></div></button>)}</div></> }

function DlpView() { const logs = [['Visited URL','Chrome opened docs.google.com','Maya Chen','Info','10:42:18'],['USB Connection','USB storage device mounted: SanDisk 64GB','Jordan Lee','Warning','10:16:04'],['File Modification','Sensitive file copied to /Downloads','Sofia Martinez','Critical','09:58:44'],['Application Launch','WhatsApp Web launched in browser','Priya Shah','Warning','09:41:22'],['Visited URL','github.com/acme/cyber-monitor','Noah Williams','Info','09:22:08']]; return <><div className="section-intro"><div><span className="section-kicker">DATA LOSS PREVENTION</span><h2>Activity logs & forensics</h2><p>Immutable event stream across your organization.</p></div><div className="table-tools"><div className="search"><Search /><input placeholder="Search event logs..." /></div><button className="filter-button"><Filter /> Filters <ChevronDown /></button></div></div><div className="panel table-panel"><div className="log-summary"><div><AlertTriangle /><span><b>4 critical events</b><small>Require review</small></span></div><div><Usb /><span><b>12 USB events</b><small>Last 24 hours</small></span></div><div><Globe2 /><span><b>1,842 URLs visited</b><small>Last 24 hours</small></span></div></div><div className="table-scroll"><table><thead><tr><th>Event</th><th>Summary</th><th>Employee</th><th>Severity</th><th>Occurred</th><th /></tr></thead><tbody>{logs.map((l, i) => <tr key={i}><td><span className="event-type"><span className={`event-icon ${l[3].toLowerCase()}`}><Activity /></span>{l[0]}</span></td><td>{l[1]}</td><td>{l[2]}</td><td><span className={`severity ${l[3].toLowerCase()}`}>{l[3]}</span></td><td className="mono">{l[4]}</td><td><button className="row-action"><ChevronDown /></button></td></tr>)}</tbody></table></div></div></> }

function AiView({ chat, question, setQuestion, sendQuestion, onAction }: any) { return <><div className="section-intro"><div><span className="section-kicker">ASSISTED ANALYTICS</span><h2>AI insights</h2><p>Understand work patterns with explainable telemetry summaries.</p></div><button className="button primary" onClick={() => onAction('AI report generated for Maya Chen')}><Sparkles /> Generate AI report</button></div><div className="ai-layout"><div className="panel report-panel"><div className="report-head"><div><span className="section-kicker">DAILY REPORT · OCT 16, 2026</span><h2>Maya Chen</h2></div><button className="select-button">Change employee <ChevronDown /></button></div><div className="score-row"><div className="score"><strong>87</strong><span>Productivity score</span></div><div className="stats"><div><span>Tracked time</span><b>8h 14m</b></div><div><span>Active work</span><b>6h 42m</b></div><div><span>Idle time</span><b>1h 32m</b></div></div></div><div className="summary-box"><Sparkles /><p>Maya had a highly productive morning focused on product design and engineering collaboration. Activity peaked between 09:00 and 12:00. There were two short idle periods and no critical policy violations detected.</p></div><div className="app-breakdown"><h3>Application categories</h3><div className="stacked-bar"><i /><i /><i /><i /></div><div className="legend"><span><i className="productive" />Productive <b>62%</b></span><span><i className="communication" />Communication <b>18%</b></span><span><i className="neutral" />Neutral <b>14%</b></span><span><i className="unproductive" />Unproductive <b>6%</b></span></div></div><div className="top-apps"><h3>Top applications</h3>{[['Figma','3h 12m','productive'],['Visual Studio Code','2h 08m','productive'],['Slack','1h 22m','communication'],['Chrome','56m','neutral']].map(a => <div className="app-row" key={a[0]}><span className="app-bullet">{a[0][0]}</span><b>{a[0]}</b><div className="app-bar"><i className={a[2]} style={{ width: a[1] === '3h 12m' ? '82%' : a[1] === '2h 08m' ? '62%' : a[1] === '1h 22m' ? '41%' : '28%' }} /></div><span>{a[1]}</span></div>)}</div></div><div className="panel chat-panel"><div className="panel-head"><div><span className="section-kicker">WORKPLACE Q&A</span><h2>Ask telemetry</h2></div><span className="ai-online"><span className="live-pulse" />AI online</span></div><div className="chat-messages">{chat.map((m: any, i: number) => <div className={`chat-message ${m.role}`} key={i}><div className="chat-avatar">{m.role === 'ai' ? <Sparkles /> : 'AL'}</div><p>{m.text}</p></div>)}</div><div className="chat-input"><input value={question} onChange={e => setQuestion(e.target.value)} onKeyDown={e => { if (e.key === 'Enter' && !e.nativeEvent.isComposing && e.keyCode !== 229) sendQuestion() }} placeholder="Ask about this employee's activity..." /><button onClick={sendQuestion}><Zap /></button></div><small className="chat-disclaimer">AI-generated insights should be reviewed before taking action.</small></div></div></> }

function AuditView() {
  const [items, setItems] = useState<any[]>([])
  const [actions, setActions] = useState<string[]>([])
  const [action, setAction] = useState('')
  const [actor, setActor] = useState('')
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)

  const load = () => {
    setLoading(true)
    const params = new URLSearchParams()
    if (action) params.set('action', action)
    if (actor) params.set('actor', actor)
    params.set('limit', '100')
    apiJson(`/api/audit?${params.toString()}`)
      .then((d: any) => { setItems(d.items || []); setTotal(d.total || 0) })
      .catch(() => setItems([]))
      .finally(() => setLoading(false))
  }

  useEffect(() => { apiJson('/api/audit/actions').then((d: any) => setActions(d.actions || [])).catch(() => {}) }, [])
  useEffect(() => { load() }, [action, actor])

  return <>
    <div className="section-intro"><div><span className="section-kicker">ACCOUNTABILITY</span><h2>Admin audit log</h2><p>Append-only record of every privileged action, with actor, IP and time.</p></div><div className="live-count"><span className="live-pulse" />{total} entries</div></div>
    <div className="panel table-panel">
      <div className="panel-head"><div className="table-tools"><div className="search"><Search /><input placeholder="Filter by actor…" value={actor} onChange={e => setActor(e.target.value)} /></div><select className="audit-select" value={action} onChange={e => setAction(e.target.value)}><option value="">All actions</option>{actions.map(a => <option key={a} value={a}>{a}</option>)}</select><button className="button ghost small" onClick={load}><RefreshCw /> Refresh</button></div></div>
      <div className="table-scroll"><table><thead><tr><th>Time</th><th>Actor</th><th>Role</th><th>Action</th><th>Target</th><th>IP</th></tr></thead><tbody>
        {loading ? <tr><td colSpan={6} className="audit-empty">Loading…</td></tr>
          : items.length === 0 ? <tr><td colSpan={6} className="audit-empty">No audit entries match.</td></tr>
          : items.map((r: any) => <tr key={r.id}><td className="mono">{r.at ? new Date(r.at).toLocaleString() : '—'}</td><td>{r.actor}</td><td><span className="severity info">{r.role}</span></td><td className="mono">{r.action}</td><td>{r.target_employee_id || '—'}</td><td className="mono">{r.ip || '—'}</td></tr>)}
      </tbody></table></div>
    </div>
  </>
}

function AdminView({ active, onAction }: any) { return <><div className="section-intro"><div><span className="section-kicker">GOVERNANCE</span><h2>{active === 'Alerts & Rules' ? 'Alerts & rules engine' : 'Console users & RBAC'}</h2><p>{active === 'Alerts & Rules' ? 'Configure detection rules and triage fired alerts.' : 'Manage access scopes and immutable console activity.'}</p></div><button className="button primary" onClick={() => onAction(active === 'Alerts & Rules' ? 'New rule form opened' : 'Invite user form opened')}><Users /> {active === 'Alerts & Rules' ? 'Create rule' : 'Invite user'}</button></div><div className="admin-grid"><div className="panel table-panel"><div className="panel-head"><div><span className="section-kicker">{active === 'Alerts & Rules' ? 'FIRED ALERTS' : 'ADMINISTRATORS'}</span><h2>{active === 'Alerts & Rules' ? 'Recent security events' : 'Console access'}</h2></div><button className="more"><MoreHorizontal /></button></div>{active === 'Alerts & Rules' ? <div className="alert-list">{[['Critical','Sensitive file transfer detected','Sofia Martinez','2m ago'],['Warning','Unapproved USB device connected','Jordan Lee','26m ago'],['Critical','DLP keyword match: client_secrets','Maya Chen','1h ago'],['Info','New endpoint enrolled','IT Provisioning','2h ago']].map(a => <div className="alert-row" key={a[1]}><div className={`alert-symbol ${a[0].toLowerCase()}`}><AlertTriangle /></div><div><b>{a[1]}</b><span>{a[2]} · {a[3]}</span></div><strong className={`severity ${a[0].toLowerCase()}`}>{a[0]}</strong></div>)}</div> : <div className="user-list">{[['Alex Liu','SuperAdmin','All employees'],['Morgan Reed','ITStaff','Engineering · 84 endpoints'],['Taylor Kim','Manager','Design · 32 endpoints'],['Jamie Park','Viewer','Finance · 18 endpoints']].map(u => <div className="user-row" key={u[0]}><div className="avatar">{u[0].split(' ').map(x => x[0]).join('')}</div><div><b>{u[0]}</b><span>{u[1]} · {u[2]}</span></div><MoreHorizontal /></div>)}</div>}</div><div className="panel rule-panel"><div className="panel-head"><div><span className="section-kicker">{active === 'Alerts & Rules' ? 'RULE CONFIGURATOR' : 'AUDIT LOG'}</span><h2>{active === 'Alerts & Rules' ? 'Detection rules' : 'Recent console actions'}</h2></div></div>{active === 'Alerts & Rules' ? <div className="rule-form"><label>Rule name<input placeholder="e.g. Sensitive file transfer" /></label><label>Trigger type<button className="select-button full">Keyword <ChevronDown /></button></label><label>Severity<button className="select-button full">Critical <ChevronDown /></button></label><button className="button primary full" onClick={() => onAction('Detection rule saved')}>Save detection rule</button></div> : <div className="audit-list">{['Viewed screenshot gallery','Started remote session · MAYA-MBP-01','Asked AI about Maya Chen','Updated rule configuration'].map((x, i) => <div key={x}><Clock3 /><span><b>{x}</b><small>{i + 2} minutes ago · Alex Liu</small></span></div>)}</div>}</div></div></> }

