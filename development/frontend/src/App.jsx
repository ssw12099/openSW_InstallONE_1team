import { useState, useEffect, useCallback, useRef } from 'react';
import { Layers, ArrowUpRight, Monitor, Network, Package, Clock3, Plus, RefreshCw, CircleAlert } from 'lucide-react';
import { api, restoreConversation } from './api';
import Conversation from './components/Conversation';
import Seats from './components/Seats';
import SeatMap from './components/SeatMap';
import LayoutEditor from './components/LayoutEditor';
import { formatSeats } from './layout';
import History from './components/History';
import Admin from './components/Admin';
import Programs from './components/Programs';
import Labs from './components/Labs';
import LabCreate from './components/LabCreate';
import Monitoring from './components/Monitoring';
import './App.css';

export default function App({ operatorControls }) {
  const [catalog, setCatalog] = useState(null);
  const [jobs, setJobs] = useState([]);
  const [jobDetail, setJobDetail] = useState(null);
  const [lab, setLab] = useState(localStorage.getItem('installone-lab') || '');
  const [conversation, setConversation] = useState(null);
  const [draft, setDraft] = useState(null);
  const [turnState, setTurnState] = useState(null);
  const [discussionJob, setDiscussionJob] = useState(null);
  const [selected, setSelected] = useState(localStorage.getItem('installone-history'));
  const [page, setPage] = useState(() => {
    const saved = localStorage.getItem('installone-page');
    return ['install', 'monitoring', 'history', 'pcs', 'programs', 'labs'].includes(saved) ? saved : 'install';
  });
  const [conversations, setConversations] = useState([]);
  const openProgramSearch = useRef(false);
  useEffect(() => { localStorage.setItem('installone-page', page); }, [page]);
  useEffect(() => {
    if (page !== 'programs' || !openProgramSearch.current) return;
    openProgramSearch.current = false;
    const heading = document.getElementById('program-search-heading');
    heading?.focus({ preventScroll: true });
    heading?.scrollIntoView({ block: 'start' });
  }, [page]);
  function goToProgramSearch() {
    openProgramSearch.current = true;
    setPage('programs');
  }
  useEffect(() => {
    if (selected) localStorage.setItem('installone-history', selected);
    else localStorage.removeItem('installone-history');
  }, [selected]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const errorDialog = useRef(null);
  useEffect(() => { if (error && !errorDialog.current?.open) errorDialog.current?.showModal(); }, [error]);
  function dismissError() { errorDialog.current?.close(); setError(''); }
  const [aiStatus, setAIStatus] = useState(null);
  const refreshCatalog = useCallback(async () => {
    const c = await api('/catalog'); setCatalog(c);
    setLab(current => [...c.labs, ...(c.archived_labs || [])].some(l => l.id === current) ? current : c.labs.length === 1 ? c.labs[0].id : '');
    return c;
  }, []);
  const refreshJobs = useCallback(async () => { setJobs(await api('/jobs?summary=true')); }, []);
  const refresh = useCallback(async () => {
    const [current] = await Promise.all([refreshCatalog(), refreshJobs()]);
    return current;
  }, [refreshCatalog, refreshJobs]);
  async function run(action) {
    setBusy(true); setError('');
    try { await action(); } catch (err) { setError(err.message); } finally { setBusy(false); }
  }
  async function sendTurn(request, action = 'AI 답변') {
    setTurnState({ status: 'pending', text: request.text, action });
    try {
      const response = await api('/conversations/turn', request);
      setConversation(response);
      localStorage.setItem('installone-conversation', response.conversation_id);
      setTurnState({ status: response.status === 'ai_error' ? 'error' : 'complete', action });
      if (response.status === 'ai_error') setError(response.question);
      return response;
    } catch (err) {
      setTurnState({ status: 'error', action });
      throw err;
    }
  }
  useEffect(() => {
    let current = true;
    async function load() {
      await refresh();
      const restored = await restoreConversation();
      if (current && restored) {
        setConversation(restored);
        if (restored.lab_id) { setLab(restored.lab_id); localStorage.setItem('installone-lab', restored.lab_id); }
      }
    }
    load().catch(err => { if (current) setError(err.message); });
    return () => { current = false; };
  }, [refresh]);
  useEffect(() => {
    if (page !== 'history' || !lab) return;
    let current = true;
    api('/conversations?lab_id=' + encodeURIComponent(lab)).then(records => {
      if (current) setConversations(records);
    }).catch(err => { if (current) setError(err.message); });
    return () => { current = false; };
  }, [page, lab, jobs]);
  useEffect(() => {
    if (conversation?.status !== 'interpreting') return;
    const timer = setTimeout(() => api('/conversations/' + conversation.conversation_id)
      .then(response => {
        setConversation(response);
        if (response.status !== 'interpreting') setTurnState({ status: response.status === 'ai_error' ? 'error' : 'complete', action: 'AI 답변' });
      }).catch(err => setError(err.message)), 1200);
    return () => clearTimeout(timer);
  }, [conversation]);
  const running = jobs.some(j => j.state === 'running');
  useEffect(() => {
    if (!running) return;
    let stopped = false; let timer;
    async function poll() {
      try { await refreshJobs(); } catch (err) { if (!stopped) setError(err.message); }
      if (!stopped) timer = setTimeout(poll, 1200);
    }
    timer = setTimeout(poll, 1200);
    return () => { stopped = true; clearTimeout(timer); };
  }, [running, refreshJobs]);
  const archived = catalog?.archived_labs?.some(l => l.id === lab);
  const devices = catalog?.devices.filter(d => d.lab_id === lab) || [];
  const labJobs = jobs.filter(j => j.plan.lab_id === lab);
  const unfinishedJob = labJobs.find(j => ['running', 'needs_review'].includes(j.state));
  function viewJob(id) { setSelected(id); setPage('history'); requestAnimationFrame(() => window.scrollTo({ top: 0 })); }
  const historyId = selected?.startsWith('chat:') ? null : labJobs.some(j => j.id === selected) ? selected : labJobs[0]?.id;
  const discussionId = conversation?.job_id || discussionJob;
  const detailId = page === 'history' ? historyId : page === 'install' && labJobs.some(j => j.id === discussionId) ? discussionId : null;
  useEffect(() => {
    if (!detailId) return;
    let current = true;
    api('/jobs/' + detailId).then(job => { if (current) setJobDetail(job); })
      .catch(err => { if (current) setError(err.message); });
    return () => { current = false; };
  }, [detailId, jobs]);
  const contextJob = jobDetail?.id === discussionId && jobDetail.plan.lab_id === lab ? jobDetail : null;
  const errorResultJob = page === 'install' ? contextJob || unfinishedJob : page === 'history' && jobDetail?.id === historyId ? jobDetail : null;
  // Seats picked on the seat map go to the front of the request draft, e.g. "1~4번, 7번 PC에 ".
  function putSeatsInRequest(seats) {
    const key = `${lab}:${conversation?.conversation_id || contextJob?.id || 'new'}`;
    const phrase = `${formatSeats(seats)} PC에 `;
    setDraft(current => {
      const same = current?.key === key;
      return { key, text: same && current.text ? `${phrase}${current.text}` : phrase, editing: same && current.editing };
    });
    requestAnimationFrame(() => {
      const box = document.getElementById('request');
      if (box) { box.scrollIntoView({ behavior: 'smooth', block: 'center' }); box.focus(); }
    });
  }
  async function newConversation() {
    if (conversation?.status === 'ready') {
      await api('/plans/discard', { plan_id: conversation.plan_id, version: conversation.plan_version });
    }
    setConversation(null); localStorage.removeItem('installone-conversation'); setDiscussionJob(null);
    setTurnState(null);
  }
  async function selectLab(value) {
    if (value !== lab) {
      await api('/monitoring/stop-all', {});
    }
    await newConversation();
    setLab(value); setSelected(null); localStorage.setItem('installone-lab', value);
  }
  async function createLab(name) {
    const result = await api('/labs', { name });
    await refreshCatalog();
    await selectLab(result.id);
    setPage('pcs');
  }
  async function resumeConversation(record) {
    const restored = await api('/conversations/' + record.conversation_id);

    if (restored.lab_id && restored.lab_id !== lab) {
      await api('/monitoring/stop-all', {});
    }

    setTurnState(null);
    setConversation(restored); setDiscussionJob(restored.job_id || null);
    setLab(restored.lab_id || lab); localStorage.setItem('installone-lab', restored.lab_id || lab);
    localStorage.setItem('installone-conversation', restored.conversation_id); setPage('install');
  }
  async function discussJob(job, text) {
    setTurnState(null);
    const linked = job.conversations?.find(c => c.job_id === job.id);
    const restored = linked ? await api('/conversations/' + linked.conversation_id) : null;
    if (!restored) await newConversation();
    setDiscussionJob(job.id); setPage('install');
    if (restored) {
      setConversation(restored);
      localStorage.setItem('installone-conversation', restored.conversation_id);
    }
    if (text) {
      await sendTurn({ text, lab_id: job.plan.lab_id, job_id: job.id,
        conversation_id: restored?.conversation_id || null, version: restored?.version || 0 }, '결과·원인 설명');
    }
  }
  const pages = [['install', '프로그램 설치', Plus], ['monitoring', '모니터링', Monitor], ['history', '작업 내역', Clock3], ['pcs', 'PC 연결', Network], ['labs', '실습실 관리', Layers], ['programs', '프로그램 관리', Package]];
  const mock = catalog?.server.executor === 'mock';
  // Sidebar groups follow the task order: install, then lab state, then settings. 실습실 관리 stays inside the workspace bar.
  const navGroups = [['설치', ['install', 'history']], ['실습실', ['monitoring', 'pcs']], ['관리', ['programs']]];
  return <div className="app app-shell">
    <aside className="sidebar"><a className="brand" href="#" onClick={e => { e.preventDefault(); setPage('install'); }}><span className="brand-icon"><Layers size={22}/></span>Install<span>ONE</span></a>
      <nav aria-label="주 메뉴">{navGroups.map(([group, ids]) => <div className="nav-group" key={group}><p className="nav-label">{group}</p>{ids.map(id => pages.find(([pid]) => pid === id)).map(([id, title, Icon]) => <button key={id} className={page === id ? 'active' : ''} aria-current={page === id ? 'page' : undefined} onClick={() => setPage(id)}><Icon size={18}/>{title}</button>)}</div>)}</nav>
      <div className="sidebar-foot"><span className="environment"><span className="dot"/>{mock ? catalog?.server.ai === 'haigpt' ? '실제 AI · 설치 체험' : '체험 모드' : '로컬 테스트'}</span>{operatorControls}</div></aside>
    <div className="app-body">
    <main className="main">
      <div className="mode-note">{!catalog ? '관리 화면에 연결하고 있습니다.' : mock ? '성공과 실패가 섞인 4대의 체험 예시입니다. 실제 PC는 변경하지 않습니다.' : '승인된 테스트 PC에 설치합니다. 학생 계정 사용은 별도로 확인해 주세요.'}
        {catalog?.server.ai === 'mock' ? <span> · 요청 해석도 모의 동작입니다.</span> : catalog && <><span> · 요청은 실제 HaiGPT가 해석합니다.</span><button className="text-button ai-check" disabled={busy} onClick={() => run(async () => setAIStatus(await api('/ai/check', {})))}>AI 연결 확인</button></>}
        {aiStatus && <p role="status" className={aiStatus.status === 'connected' ? 'ai-connected' : 'ai-failed'}>{aiStatus.model && `${aiStatus.model} · `}{aiStatus.message}</p>}</div>
      {error && <dialog className="operator-dialog error-dialog" ref={errorDialog} role="alertdialog" aria-labelledby="error-title" aria-describedby="error-message" onCancel={event => { event.preventDefault(); dismissError(); }}>
        <h2 id="error-title"><CircleAlert size={26} aria-hidden="true"/>작업을 진행하지 못했어요</h2>
        <p id="error-message">{error}</p>
        <div className="button-group">
          <button className={errorResultJob ? 'secondary-button' : 'primary-button'} aria-label="오류 닫기" onClick={dismissError}>{errorResultJob ? '닫기' : '확인'}</button>
          {errorResultJob && <button className="primary-button" onClick={() => { dismissError(); viewJob(errorResultJob.id); }}>작업 내역에서 결과 확인 <ArrowUpRight size={17}/></button>}
        </div>
      </dialog>}
      {!catalog ? <div className="panel empty-state">화면을 준비하고 있어요…</div> : <>
        <div className="page-heading"><div><p className="eyebrow">{page === 'install' ? '실습실 준비, 더 간편하게' : 'INSTALLONE WORKSPACE'}</p><h1>{page === 'install' ? '필요한 프로그램을 한 번에.' : pages.find(p => p[0] === page)[1]}</h1><p>{page === 'install' ? '어디에 무엇을 설치할지만 알려 주세요. 나머지는 InstallONE이 진행합니다.' : page === 'monitoring' ? '선택한 실습실의 PC 화면을 한곳에서 확인하세요.' : page === 'labs' ? '실습실 이름과 등록 PC를 관리하세요.' : page === 'pcs' ? '처음 한 번 연결하면, 다음부터 실습실만 선택하면 됩니다.' : page === 'programs' ? '필요한 프로그램을 추가해 두고 언제든 다시 사용하세요.' : '진행 상황과 채팅 기록을 확인하고, 하던 대화를 이어가세요.'}</p></div>
          <button className="icon-button" aria-label="새로고침" disabled={busy} onClick={() => run(refresh)}><RefreshCw size={19}/></button></div>
        {(page !== 'install' || catalog.labs.length > 0) && <div className="workspace-bar"><label htmlFor="lab">실습실<select id="lab" value={lab} disabled={busy} onChange={e => run(() => selectLab(e.target.value))}><option value="">실습실을 선택하세요</option>{catalog.labs.map(l => <option key={l.id} value={l.id}>{l.name}</option>)}{(page === 'history' || archived) && <optgroup label="삭제한 실습실 · 기록 조회">{catalog.archived_labs?.map(l => <option key={l.id} value={l.id}>{l.name} (삭제됨)</option>)}</optgroup>}</select></label>
          <div className="workspace-info"><Monitor size={17}/><strong>{devices.length}대</strong><span>등록됨</span><span className="divider"/><span>{catalog.profiles.length}개 프로그램 사용 가능</span></div>
          <button className="text-button" onClick={() => setPage('labs')}>실습실 관리 <ArrowUpRight size={15}/></button></div>}
        {archived && (page !== 'install' || catalog.labs.length > 0) && <section className="panel">삭제한 실습실입니다. 작업 내역에서 기록을 확인하거나 다른 실습실을 선택하세요.</section>}
        {(page === 'pcs' || (page === 'install' && !catalog.labs.length)) && <LabCreate first={page === 'install'} busy={busy} run={run} onCreate={createLab}/>}
        {page === 'install' && catalog.labs.length > 0 && !archived && <div className="install-layout"><div><ol className="steps"><li className={lab ? 'done' : 'current'}><span>1</span>실습실 선택</li><li className={conversation?.status === 'ready' ? 'done' : 'current'}><span>2</span>프로그램 요청</li><li className={conversation?.status === 'ready' ? 'current' : ''}><span>3</span>확인 후 설치</li></ol>
          {discussionId && labJobs.some(j => j.id === discussionId) && !contextJob ? <div className="panel">작업 결과를 불러오고 있어요…</div> : <Conversation key={`${lab}:${conversation?.conversation_id || contextJob?.id || 'new'}`} lab={lab} aiMode={catalog.server.ai} devices={devices} profiles={catalog.profiles} conversation={conversation} draft={draft} setDraft={setDraft} sendTurn={sendTurn} turnState={turnState} busy={busy || conversation?.status === 'interpreting'} run={run} job={contextJob} refresh={refresh} onViewJob={viewJob} onNew={newConversation} onPrograms={goToProgramSearch} onJob={async id => { setSelected(id); setConversation(await api('/conversations/' + conversation.conversation_id)); setDiscussionJob(id); await refresh(); viewJob(id); }}/>}
          <div className="help-line"><span>새 PC를 연결하시나요?</span><button className="text-button" onClick={() => setPage('pcs')}>처음 한 번만 연결 준비 <ArrowUpRight size={15}/></button></div></div>
          <Seats devices={devices} mock={mock} onManage={() => setPage('pcs')}/></div>}
        {page === 'install' && catalog.labs.length > 0 && !archived && lab && <SeatMap key={lab} devices={devices} saved={catalog.layouts?.[lab]} mock={mock} onUse={putSeatsInRequest} onEdit={() => setPage('pcs')}/>}
        {page === 'history' && <History key={lab} archived={archived} conversations={conversations.filter(c => c.lab_id === lab)} onResume={record => run(() => resumeConversation(record))} jobs={labJobs} detail={jobDetail} selected={selected} setSelected={setSelected} busy={busy} run={run} refresh={refresh} onDiscuss={(job, text) => run(() => discussJob(job, text))}/>}
        {page === 'monitoring' && !archived && <Monitoring key={lab} lab={lab} devices={devices} onManage={() => setPage('pcs')}/>}
        {page === 'pcs' && lab && !archived && <Admin key={lab} catalog={catalog} lab={lab} devices={devices} busy={busy} run={run} refresh={refreshCatalog} onManageLabs={() => setPage('labs')}/>}
        {page === 'pcs' && lab && !archived && <LayoutEditor key={`${lab}:${devices.length}`} lab={lab} devices={devices} saved={catalog.layouts?.[lab]} busy={busy} run={run} refresh={refreshCatalog}/>}
        {page === 'labs' && <Labs onAdd={() => setPage('pcs')} catalog={catalog} busy={busy} run={run} refresh={refreshCatalog} onManage={async id => { await selectLab(id); setPage('pcs'); }} onRemoved={async id => { if (id === lab) await selectLab(''); }}/>}
        {page === 'programs' && <Programs key={lab} catalog={catalog} devices={devices} busy={busy} run={run} refresh={refresh} onPCs={() => setPage('pcs')} onInstall={() => setPage('install')}/>}
        <footer><span>InstallONE · 실습실을 준비하는 더 쉬운 방법</span><details><summary>개발 환경 정보</summary><p>localhost 전용 · 담당자 로그인 8시간 유지<br/>해석 {catalog.server.ai} / 실행 {catalog.server.executor}<br/>소스 {catalog.server.source_sha256.slice(0,12)}</p></details></footer>
      </>}
    </main></div>
  </div>;
}
