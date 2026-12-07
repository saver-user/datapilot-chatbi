"use client";

import { useEffect, useRef, useState } from "react";
import { sendChatMessage, checkBackendHealth } from "@/lib/api";
import type { AttributionReport, CatalogTable, ChatMessage, MetricDefinition } from "@/lib/types";
import Icon, { BrandMark } from "./Icon";
import type { IconName } from "./Icon";
import ChatInput, { fileKind } from "./ChatInput";
import MessageBubble from "./MessageBubble";
import AttributionReportView from "./AttributionReport";
import WorkspaceSwitcher from "./WorkspaceSwitcher";

const EXAMPLE = "2026年10月华东 GMV 为什么下降？按类目和渠道拆开看";
const prompts: { icon: IconName; label: string; text: string; tag: string }[] = [
  {icon: "target", label: "找到变化背后的线索", text: EXAMPLE, tag: "归因分析"},
  {icon: "chart", label: "看清地区销售表现", text: "每个地区的订单总额是多少", tag: "数据查询"},
  {icon: "layers", label: "对比全国经营变化", text: "2026年10月全国 GMV 为什么变化？", tag: "维度拆解"},
];
type View = "overview" | "chat" | "catalog" | "metrics";
const navItems: { id: View; label: string; icon: IconName }[] = [
  {id:"overview",label:"分析总览",icon:"grid"}, {id:"chat",label:"智能问数",icon:"chat"},
  {id:"catalog",label:"数据目录",icon:"database"}, {id:"metrics",label:"指标口径",icon:"book"},
];
const generateId = () => Math.random().toString(36).slice(2) + Date.now().toString(36);

export default function ChatWindow({ tables, metrics }: { tables: CatalogTable[]; metrics: MetricDefinition[] }) {
  const [view,setView] = useState<View>("overview");
  const [messages,setMessages]=useState<ChatMessage[]>([]);
  const [isSending,setIsSending]=useState(false);
  const [activeFiles,setActiveFiles]=useState<File[]>([]);
  const previewUrls=useRef<string[]>([]);
  const [health,setHealth]=useState<"checking"|"online"|"offline">("checking");
  const [sample,setSample]=useState<AttributionReport|null>(null);
  const [sampleError,setSampleError]=useState("");
  const [sampleLoading,setSampleLoading]=useState(true);
  const [refreshKey,setRefreshKey]=useState(0);
  const [filter,setFilter]=useState("");
  const [toast,setToast]=useState("");
  const sessionId=useRef(generateId());
  const abortRef=useRef<AbortController|null>(null);
  const inFlight=useRef(false);
  const endRef=useRef<HTMLDivElement>(null);

  useEffect(()=>{ const controller=new AbortController(); const timer=setTimeout(()=>controller.abort(),5000); checkBackendHealth(controller.signal).then(ok=>setHealth(ok?"online":"offline")).catch(()=>setHealth("offline")); return()=>{clearTimeout(timer);controller.abort();}; },[refreshKey]);
  useEffect(()=>{ const controller=new AbortController(); let alive=true; setSampleLoading(true); setSampleError(""); let received=false;
    sendChatMessage({message:EXAMPLE},{onAttribution:event=>{received=true;if(alive)setSample(event.report);},onError:event=>{if(alive)setSampleError(event.message);}},controller.signal)
      .then(()=>{if(alive&&!received)setSampleError(prev=>prev||"样例分析暂未返回，请重试。");})
      .catch(error=>{if(alive&&error.name!=="AbortError")setSampleError("无法读取样例分析，请检查分析服务后重试。");})
      .finally(()=>{if(alive)setSampleLoading(false);});
    return()=>{alive=false;controller.abort();};
  },[refreshKey]);
  useEffect(()=>{if(view==="chat")endRef.current?.scrollIntoView({behavior:"smooth",block:"end"});},[messages,view]);
  useEffect(()=>{if(view!=="chat")window.scrollTo({top:0,behavior:"auto"});},[view]);
  useEffect(()=>()=>{abortRef.current?.abort();previewUrls.current.forEach(url=>URL.revokeObjectURL(url));},[]);
  useEffect(()=>{if(!toast)return;const timer=setTimeout(()=>setToast(""),2500);return()=>clearTimeout(timer);},[toast]);

  function update(id:string, patch:Partial<ChatMessage>) {setMessages(prev=>prev.map(m=>m.id===id?{...m,...patch}:m));}
  async function handleSend(text:string, selectedFiles?:File[]) {
    if(inFlight.current)return false;
    const files=selectedFiles??activeFiles;
    const attachments=files.map(file=>{const kind=fileKind(file.name);const previewUrl=kind==="image"?URL.createObjectURL(file):undefined;if(previewUrl)previewUrls.current.push(previewUrl);return {name:file.name,size:file.size,kind,previewUrl};}); inFlight.current=true;setView("chat");setIsSending(true);
    const id=generateId(); const controller=new AbortController();abortRef.current=controller;
    setMessages(prev=>[...prev,{id:generateId(),role:"user",content:text,attachments},{id,role:"assistant",content:"",pending:true}]);
    let settled=false;let success=false;
    try { await sendChatMessage({message:text,session_id:sessionId.current,include_trace:true,files,history:messages.filter(message=>!message.pending&&!message.error).slice(-6).map(message=>({role:message.role,content:message.content.slice(0,3000)}))},{
      onTrace:event=>update(id,{trace:event.steps}),
      onStatus:event=>update(id,{status:event.message}),
      onAttachments:event=>update(id,{sources:event.files}),
      onAttribution:event=>update(id,{attribution:event.report}),
      onRetrieval:event=>update(id,{retrieval:{tables:event.tables,metrics:event.metrics}}),
      onSql:event=>update(id,{sql:event.sql}),onResult:event=>update(id,{result:{columns:event.columns,rows:event.rows}}),
      onAnswer:event=>{setHealth("online");settled=true;success=true;update(id,{content:event.content,pending:false});},
      onError:event=>{settled=true;success=false;update(id,{error:event.message,pending:false});},
    },controller.signal);
      if(!settled)update(id,{pending:false,error:"分析连接已结束，未收到完整回答，请重试。"});
    } catch(error) { success=false; if(!controller.signal.aborted)setHealth("offline"); update(id,{pending:false,error:controller.signal.aborted?"已停止本次回答。":"连接分析服务失败，请检查服务后重试。"}); }
    finally {inFlight.current=false;setIsSending(false);abortRef.current=null;}
    if(success&&files.length)setActiveFiles(files);
    return success;
  }
  function newConversation(){if(inFlight.current)return;setMessages([]);setActiveFiles([]);previewUrls.current.forEach(url=>URL.revokeObjectURL(url));previewUrls.current=[];sessionId.current=generateId();setView("chat");}
  async function exportReport() {
    const report=view==="chat" ? messages.filter(message=>message.role==="assistant"&&!message.pending&&!message.error&&message.content).map(message=>({content:message.content,sources:message.sources,sql:message.sql,result:message.result,attribution:message.attribution})) : sample;
    if(!report||(Array.isArray(report)&&!report.length)){setToast("分析完成后即可导出报告");return;}
    const blob=new Blob([JSON.stringify(report,null,2)],{type:"application/json;charset=utf-8"});const url=URL.createObjectURL(blob);const anchor=document.createElement("a");anchor.href=url;anchor.download="DataPilot-"+(view==="chat"?"会话分析":"归因报告")+".json";anchor.click();setTimeout(()=>URL.revokeObjectURL(url),1000);setToast("报告已导出，包含分析结论与查询证据");
  }
  const titles={overview:["分析总览","让每个业务判断，都有数据支撑。"],chat:["智能问数","用业务语言提问，让分析自然发生。"],catalog:["数据目录","了解数据从哪里来，以及它们如何关联。"],metrics:["指标口径","统一业务定义，让每次分析说同一种语言。"]};
  const subtitle=titles[view];
  const visibleTables=tables.filter(t=>(t.table+t.description+t.columns.map(c=>c.name+c.description).join("")).toLowerCase().includes(filter.toLowerCase()));

  return <div className="app-shell">
    <aside className="sidebar"><a className="brand" href="/" aria-label="DataPilot 首页"><BrandMark/><span>DataPilot<small>DATA INTELLIGENCE</small></span></a>
      <WorkspaceSwitcher tableCount={tables.length} metricCount={metrics.length} onNavigate={nextView=>{setView(nextView);setFilter("");}}/>
      <button className="new-analysis" onClick={newConversation} disabled={isSending}><Icon name="plus" size={18}/>发起新分析<span>↗</span></button>
      <div className="nav-caption">工作空间</div><nav className="main-nav" aria-label="工作空间">{navItems.map(item=><button key={item.id} aria-label={item.label} title={item.label} aria-current={view===item.id?"page":undefined} className={view===item.id?"nav-item active":"nav-item"} onClick={()=>{setView(item.id);setFilter("");}}><Icon name={item.icon} size={19}/><span>{item.label}</span>{item.id==="chat"&&<span className="nav-tag">AI</span>}{view===item.id&&<i/>}</button>)}</nav>
      <div className="sidebar-context"><div className="nav-caption">当前会话 <span>仅本页</span></div>{messages.filter(m=>m.role==="user").slice(-3).reverse().map(m=><button key={m.id} onClick={()=>setView("chat")} className="recent-item"><Icon name="chat" size={14}/><span>{m.content}</span></button>)}{!messages.length&&<p className="no-history">新的洞察，从第一个问题开始</p>}</div>
      <div className="sidebar-bottom"><div className="connection-card"><span className={health==="online"?"status-dot":"status-dot status-dot--muted"}/><div>分析服务<small>{health==="online"?"已连接 · 本地环境":health==="checking"?"正在连接…":"连接不可用"}</small></div><Icon name="database" size={17}/></div><div className="profile"><span className="profile-avatar">DP</span><div>数据探索者<small>DataPilot Workspace</small></div><span className="profile-version">v0.1</span></div></div>
    </aside>
    <div className="workspace"><header className="topbar"><div className="breadcrumbs"><span>工作空间</span><Icon name="chevron" size={12}/><strong>{subtitle[0]}</strong></div><div className="topbar-right"><span className="environment"><span className="status-dot"/>本地样例环境</span><span className="top-avatar" aria-label="当前工作空间">D</span></div></header>
      <main className={"main-content main-content--"+view}>
        <div className="page-heading"><div><div className="eyebrow">YOUR DATA, A CLEARER PICTURE</div><h1>{subtitle[0]}<span className="heading-dot">.</span></h1><p>{subtitle[1]}</p></div><div className="page-actions">{view==="overview"&&<button className="button button--quiet" onClick={()=>setRefreshKey(v=>v+1)} disabled={sampleLoading}><Icon name="refresh" size={16} className={sampleLoading?"spin":""}/>刷新分析</button>}{(view==="overview"||view==="chat")&&<button className="button" onClick={exportReport} disabled={view==="chat"?!messages.some(m=>m.role==="assistant"&&!m.pending&&!m.error&&m.content):!sample}><Icon name="download" size={16}/>导出报告</button>}</div></div>
        {view==="overview"&&<>
          <section className="hero-panel"><div className="hero-copy"><span className="hero-kicker"><span/>从「发生了什么」到「为什么」</span><h2>数据会说话。<br/>让洞察走在决策前面<span>↗</span></h2><p>问一个问题，连接数据、发现变化，<br className="desktop-break"/>再沿着证据，找到下一步方向。</p><button onClick={()=>setView("chat")} className="hero-button">开启一次数据探索<Icon name="arrow" size={18}/></button></div><div className="hero-visual" aria-label="从业务问题连接到数据证据的示意图"><div className="orbit orbit-one"/><div className="orbit orbit-two"/><div className="orbit orbit-three"/><div className="orbit-center"><BrandMark/></div><div className="orbit-node node-one"><Icon name="database" size={17}/><span>业务数据</span></div><div className="orbit-node node-two"><Icon name="target" size={17}/><span>维度归因</span></div><div className="orbit-node node-three"><Icon name="check" size={17}/><span>可验证的洞察</span></div><span className="visual-caption">CONNECT THE DOTS.</span></div></section>
          <div className="overview-section-title"><div><span className="eyebrow">FEATURED ANALYSIS</span><h2>一次变化，一条证据链</h2><p>从真实样例数据中，看看 DataPilot 如何拆解业务问题。</p></div><span className="sample-label"><Icon name="database" size={13}/>实时查询样例库</span></div>
          <section className="featured-report"><div className="report-heading"><div className="report-heading-title"><span className="report-icon"><Icon name="target" size={21}/></span><div><h3>华东 GMV，为什么下降了？</h3><p><Icon name="calendar" size={13}/>2026 年 10 月<span>对比 2026 年 9 月</span><b>华东地区</b></p></div></div><span className="pill"><span className={sampleLoading?"status-dot status-dot--muted":"status-dot"}/>{sampleLoading?"正在分析":sampleError?"需要重试":"查询完成"}</span></div>
            {sampleLoading?<div className="report-skeleton" role="status"><div className="skeleton-metrics"><i/><i/><i/></div><div className="skeleton-chart"/><p>正在连接样例库，核对金额并整理归因证据…</p></div>:sampleError?<div className="sample-error"><Icon name="info"/><h3>暂时无法读取分析结果</h3><p>{sampleError}</p><button className="button" onClick={()=>setRefreshKey(v=>v+1)}>重新连接</button></div>:sample&&<AttributionReportView report={sample}/>}
          </section>
          <section className="prompt-section"><div className="section-heading"><div><h3>下一次洞察，从这里开始</h3><p>选择一个问题，或用自己的方式提问</p></div><Icon name="spark" size={21}/></div><div className="prompt-grid">{prompts.map(p=><button className="prompt-card" key={p.label} onClick={()=>handleSend(p.text)} disabled={isSending}><div><span className="prompt-icon"><Icon name={p.icon}/></span><span className="prompt-tag">{p.tag}</span></div><h4>{p.label}</h4><p>{p.text}</p><Icon name="upRight" size={17} className="prompt-arrow"/></button>)}</div></section>
        </>}
        {view==="chat"&&<div className="chat-layout"><div className="conversation" aria-live="polite" aria-relevant="additions text">{!messages.length?<div className="chat-welcome"><div className="welcome-mark"><BrandMark/></div><span className="eyebrow">MEET YOUR DATA COPILOT</span><h2>你有问题，<span>数据有线索。</span></h2><p>问业务数据，也可以上传表格、文档，或直接粘贴截图。</p><div className="welcome-prompts">{prompts.map(p=><button key={p.label} onClick={()=>handleSend(p.text)}><Icon name={p.icon} size={18}/><span>{p.text}</span><Icon name="arrow" size={16}/></button>)}</div><div className="welcome-hint"><Icon name="info" size={14}/>样例归因支持 2026 年 10 月；完整描述指标、月份和地区可获得更准确的结果。</div></div>:messages.map(m=><MessageBubble key={m.id} message={m}/>)}<div ref={endRef}/></div><div className="composer-container"><ChatInput key={sessionId.current} disabled={isSending} onSend={handleSend} contextFiles={activeFiles} onClearContext={()=>setActiveFiles([])} onStop={()=>abortRef.current?.abort()}/><p className="composer-note"><Icon name="shield" size={12}/>查询以只读方式执行 · 业务结论请结合原始证据判断</p></div></div>}
        {view==="catalog"&&<><div className="catalog-banner"><span className="catalog-symbol"><Icon name="database" size={28}/></span><div><h2>电商业务数据集</h2><p>订单、商品、用户、流量和库存，连接完整业务视角。</p></div><div className="catalog-total"><strong>{tables.length}</strong><span>张业务表</span></div></div><div className="catalog-tools"><div className="section-heading"><h3>浏览数据结构 <span className="count-label">{tables.length}</span></h3></div><label className="catalog-search"><Icon name="search" size={16}/><input placeholder="搜索表名、字段或描述" aria-label="搜索数据目录" value={filter} onChange={e=>setFilter(e.target.value)}/></label></div><div className="catalog-grid">{visibleTables.map(t=><details className="table-card" key={t.table}><summary><span className="table-symbol"><Icon name="database" size={17}/></span><div><h3>{t.table}</h3><p>{t.columns.length} 个字段</p></div><Icon name="down" size={15}/></summary><p>{t.description}</p><div className="table-fields">{t.columns.map(c=><div key={c.name}><code>{c.name}<small>{c.type}</small></code><p>{c.description}</p>{c.values&&<span className="field-values">{c.values.join(" · ")}</span>}</div>)}</div></details>)}</div>{!visibleTables.length&&<div className="quiet-note">没有找到匹配的数据表，请试试其他关键词。</div>}</>}
        {view==="metrics"&&<><div className="catalog-banner"><span className="catalog-symbol"><Icon name="book" size={28}/></span><div><h2>同一个指标，同一种理解</h2><p>每个指标都绑定明确的业务定义与计算口径。</p></div><div className="catalog-total"><strong>{metrics.length}</strong><span>个业务指标</span></div></div><div className="metrics-grid">{metrics.map((metric,index)=><article className="definition-card" key={metric.name}><div className="definition-top"><span>{String(index+1).padStart(2,"0")}</span><Icon name="layers" size={19}/></div><h2>{metric.name}</h2><p>{metric.description}</p><div className="alias-tags">{metric.aliases.slice(0,5).map(a=><span key={a}>{a}</span>)}</div><details><summary><Icon name="code" size={14}/>计算口径<Icon name="down" size={14}/></summary><pre className="sql-code">{metric.sql}</pre></details><div className="definition-source"><Icon name="database" size={12}/>{metric.tables.join(" · ")}</div></article>)}</div></>}
        {view!=="chat"&&<footer className="workspace-footer"><span><BrandMark small/>DataPilot<span>把数据，变成下一步。</span></span><span>电商样例数据 · 仅供探索与验证</span></footer>}
      </main>
    </div>{toast&&<div className="toast" role="status"><Icon name="check" size={17}/>{toast}</div>}
  </div>;
}
