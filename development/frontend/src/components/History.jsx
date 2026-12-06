import { useEffect, useState } from 'react';
import Transcript from './Transcript';
import { Monitor, CheckCircle2, CircleAlert, Sparkles, Clock3, Search, ChevronLeft, ChevronRight } from 'lucide-react';
import { api, date, label, historyOutcome, resultSummary } from '../api';
export default function History({ archived, conversations, onResume, jobs, detail, selected, setSelected, busy, run, refresh, onDiscuss }) {
  const [chat, setChat] = useState(null);
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('all');
  const [page, setPage] = useState(1);
  const isChat = Boolean(selected?.startsWith('chat:'));
  const chatId = isChat ? selected.slice(5) : null;
  useEffect(() => {
    if (!chatId) return;
    let current = true; let timer;
    async function load() {
      try {
        const record = await api('/conversations/' + chatId);
        if (!current) return;
        setChat(record);
        if (record.status === 'interpreting') timer = setTimeout(load, 1200);
      } catch (error) { if (current) setChat({ conversation_id: chatId, error: error.message }); }
    }
    load();
    return () => { current = false; clearTimeout(timer); };
  }, [chatId]);
  const selectedJob = jobs.find(j => j.id === selected) || jobs[0];
  const job = detail?.id === selectedJob?.id ? detail : null;
  const outcome = job ? historyOutcome(job) : null;
  const needsHelp = outcome?.group === 'attention';
  const chatSummary = conversations.find(c => c.conversation_id === chatId);
  const search = query.trim().toLocaleLowerCase();
  const records = isChat
    ? conversations.filter(c => `${c.title} ${date(c.updated_at)}`.toLocaleLowerCase().includes(search))
    : jobs.filter(j => {
      const result = historyOutcome(j);
      return (filter === 'all' || result.group === filter)
        && `${j.plan.profile.name} ${date(j.created)} ${result.title}`.toLocaleLowerCase().includes(search);
    });
  const pages = Math.max(1, Math.ceil(records.length / 8));
  const currentPage = Math.min(page, pages);
  function changeKind(chats) {
    setQuery(''); setFilter('all'); setPage(1);
    setSelected(chats ? 'chat:' + (conversations[0]?.conversation_id || '') : jobs[0]?.id || null);
  }
  if (!jobs.length && !conversations.length) return <section className="panel empty-state"><Clock3 size={36}/><h2>아직 작업이나 대화 내역이 없어요</h2><p>보낸 메시지와 설치 진행 상황이 여기에 저장됩니다.</p></section>;
  return <div className="history-layout"><section className="panel history-sidebar" aria-label="기록 목록">
      <div className="history-switch" role="group" aria-label="기록 종류">
        <button aria-pressed={!isChat} onClick={() => changeKind(false)}>설치 작업 <span>{jobs.length}</span></button>
        <button aria-pressed={isChat} onClick={() => changeKind(true)}>채팅 기록 <span>{conversations.length}</span></button>
      </div>
      <label className="history-search"><Search size={17} aria-hidden="true"/><input type="search" aria-label="기록 검색" placeholder={isChat ? '대화 제목·날짜 검색' : '프로그램·날짜 검색'} value={query} onChange={e => { setQuery(e.target.value); setPage(1); }}/></label>
      {!isChat && <select aria-label="작업 상태 필터" value={filter} onChange={e => { setFilter(e.target.value); setPage(1); }}>
        <option value="all">전체 상태</option><option value="running">진행 중</option><option value="attention">확인 필요·실패</option><option value="done">완료</option>
      </select>}
      <p className="history-list-count" aria-live="polite">{records.length}개 {search || filter !== 'all' ? '검색 결과' : '기록'} · 최신순</p>
      <div className="job-list history-records" key={`${isChat}:${currentPage}:${query}:${filter}`}>{records.slice((currentPage - 1) * 8, currentPage * 8).map(record => {
        const id = isChat ? 'chat:' + record.conversation_id : record.id;
        const active = isChat ? selected === id : selectedJob?.id === id;
        const result = isChat ? null : historyOutcome(record);
        const title = isChat ? record.title : record.plan.profile.name;
        return <button key={id} className={active ? 'selected' : ''} aria-current={active ? 'true' : undefined} onClick={() => setSelected(id)}>
          <span className="history-record-heading"><strong title={title}>{title}</strong>{result && <span className={`history-outcome ${result.group}`}>{result.title}</span>}</span>
          <span className="history-record-meta">{isChat ? `${record.message_count}개 메시지 · ${record.job_id ? '설치 작업 연결' : '일반 대화'}` : `${record.summary.total}대 · ${record.mode === 'mock' ? '체험 성공' : '설치 확인'} ${result.success}${result.failed ? ` · 실패 ${result.failed}` : ''}${result.review ? ` · 확인 필요 ${result.review}` : ''}`}</span>
          <time dateTime={isChat ? record.updated_at : record.created}>{date(isChat ? record.updated_at : record.created)}</time>
        </button>;
      })}</div>
      {!records.length && <p className="history-no-results">{search || filter !== 'all' ? '조건에 맞는 기록이 없습니다.' : '아직 기록이 없습니다.'}</p>}
      {pages > 1 && <nav className="history-pagination" aria-label="기록 페이지">
        <button className="icon-button" aria-label="이전 기록 페이지" disabled={currentPage === 1} onClick={() => setPage(currentPage - 1)}><ChevronLeft size={18}/></button>
        <span>{currentPage} / {pages} 페이지</span>
        <button className="icon-button" aria-label="다음 기록 페이지" disabled={currentPage === pages} onClick={() => setPage(currentPage + 1)}><ChevronRight size={18}/></button>
      </nav>}
      <p className="history-retention">{isChat ? '최근 대화 50개에서 검색 · 메시지 자동 저장' : '진행 중·확인 필요 전체 / 종료한 작업 최근 50개에서 검색'}</p>
    </section>
    <section className="panel history-detail" aria-live="polite">{isChat ? !chatId ? <p>아직 채팅 기록이 없습니다.</p> : chat?.conversation_id === chatId ? chat.error ? <p role="alert">{chat.error}</p> : <>
      <p className="eyebrow">채팅 기록</p><h2>{chatSummary?.title || '채팅 내역'}</h2><p className="history-detail-date">{date(chatSummary?.updated_at)} · {chat.messages.length}개 메시지</p>
      <button className="primary-button" disabled={busy || archived || chat.status === 'interpreting'} onClick={() => onResume(chat)}>이어서 대화하기</button><Transcript messages={chat.messages}/>{chat.status === 'interpreting' && <p>답변을 준비하고 있어요…</p>}</> : <p>채팅 내역을 불러오고 있어요…</p> : job ? <><div className="panel-heading"><span className={`section-icon${needsHelp ? ' attention' : ''}`}>{needsHelp ? <CircleAlert size={22} aria-hidden="true"/> : <CheckCircle2 size={22} aria-hidden="true"/>}</span><h2>{job.plan.profile.name} 설치</h2><span className={`history-outcome ${outcome.group}`}>{outcome.title}</span></div>
      <p className="history-detail-date">{date(job.created)} 시작 · {label(job.state)}</p>
      <p>{job.summary.completed} / {job.summary.total}대 처리됨 <span className="muted">· {job.mode === 'mock' ? `체험 결과 ${job.summary.mock_success}대 성공` : `${job.summary.real_success}대 설치 확인`}</span></p><progress value={job.summary.completed} max={job.summary.total} aria-label="PC 처리 진행률"/>
      <div className={needsHelp ? 'history-help' : 'suggestions'}>
        {needsHelp && <div className="history-help-copy"><h3>확인이 필요한 PC가 있어요</h3><p>어디서 막혔는지, 다음에 무엇을 할지 AI와 확인해 보세요.<br/>이 작업의 기록을 함께 보며 안내해 드려요.</p></div>}
        <div className="history-help-actions">
          <button className={needsHelp ? 'primary-button' : 'secondary-button'} disabled={busy || archived} onClick={() => onDiscuss(job, '이 작업의 결과와 실패 원인을 분석해 줘. 확인된 사실과 추정을 구분하고, 내가 다음에 할 일 한 가지를 쉽게 알려줘.')}>
            {needsHelp && <Sparkles size={18} aria-hidden="true"/>}{needsHelp ? 'AI와 해결 방법 확인' : 'AI로 결과 분석'}
          </button>
          <button className={needsHelp ? 'text-button' : 'secondary-button'} disabled={busy || archived} onClick={() => onDiscuss(job)}>{needsHelp ? '직접 질문하기' : '이 작업에 대해 물어보기'}</button>
        </div>
      </div>
      {job.results.map(result => {
        const events = job.events.filter(e => e.device_id === result.device_id);
        const recheck = events.findLast(e => e.stage === 'reconcile');
        const complete = ['installed', 'reused', 'verified_after_review'].includes(result.status);
        return <article className="result-card" key={result.device_id}><div className="panel-heading"><Monitor size={22}/><h3>{result.seat}번 PC</h3><span className={`status ${result.status}`}>{result.status === 'connection_failed' && ['package_manager_error', 'package_manager_timeout'].includes(result.detail.reason) ? '프로그램 준비 실패' : label(result.status)}</span></div>
        <p>{resultSummary(result, events.at(-1)?.stage)}</p>
        {result.status === 'needs_review' && <p className="blocked-install">{recheck ? '재확인했지만 아직 설치 완료 여부를 확정하지 못했어요. 아래 확인 결과에 따라 조치한 뒤 다시 확인해 주세요.' : '완료 여부를 확인하기 전까지 이 PC에는 다른 프로그램도 설치할 수 없어요. 아래 버튼으로 먼저 확인해 주세요.'}</p>}
        {recheck && <p className="muted">최근 재확인 요청: {date(recheck.created)}</p>}
        {['needs_review', 'connection_failed', 'verification_failed'].includes(result.status) && result.detail.message && <p>{result.detail.message}</p>}
        {['needs_review', 'verification_failed'].includes(result.status) && <button className={result.status === 'needs_review' ? 'primary-button' : 'secondary-button'} disabled={busy} onClick={() => run(async () => { await api(`/jobs/${job.id}/devices/${result.device_id}/reconcile`, {}); await refresh(); })}>설치 상태 다시 확인</button>}
        {complete && job.mode === 'ssh' && job.launch && result.detail.launch_ready === true && <p className="muted">대상 PC의 시작 메뉴에서 <strong>{job.launch.menu[0]}</strong>를 검색해 열어 주세요.</p>}
        <details><summary>자세한 결과</summary>
        {result.detail.message && <p>{result.detail.message}</p>}
        <p>버전: {result.detail.version || '미확인'}<br/>{job.plan.profile.engine === 'winget' ? `확인 방식: 패키지 ID·설치 목록 버전. 요청한 설치 범위: ${result.detail.scope_verified === true ? '설치 식별자·버전 확인' : '미확인'}. 프로그램 실행 기능은 별도 확인.` : `예제: ${result.detail.example || '미확인'} / pip: ${result.detail.pip || '미확인'}`}<br/>학생 계정: 미검증</p>
        {complete && job.mode === 'ssh' && job.launch && <p>시작 메뉴 → InstallONE → {job.launch.menu.join(' / ')}<br/>새 명령 프롬프트(CMD): <code>{job.launch.command}</code>{job.launch.folder && <><br/>직접 열기: Win+R → <code>{job.launch.folder}</code> → {job.launch.executable}</>}<br/>{result.detail.launch_ready === true ? '바로가기·명령 실행 경로 등록 확인.' : '바로가기·명령 실행 경로 미확인.'} 이미 열린 터미널은 다시 열어 주세요. 다른 계정에서는 로그아웃·로그인이 필요할 수 있습니다.</p>}
        {result.detail.version_mapping_verified && <p>요청 버전 {result.detail.expected_version}과 조회 버전 {result.detail.version}의 대응 확인. 공식 MSI 정보·제품 코드·설치 범위를 확인했습니다.</p>}
        {result.detail.components?.map(c => <p key={c.package_id}>{c.name}: {label(c.status)} · 버전 {c.version || '미확인'}{c.version_mapping_verified && <><br/>요청 버전 {c.expected_version}과의 대응 확인. 공식 MSI 정보·제품 코드·설치 범위를 확인했습니다.</>}</p>)}<ol className="events">{events.map(event => <li key={event.id}><small>{date(event.created)}</small><span>{event.message}</span></li>)}</ol></details></article>;
      })}
      {job.conversations?.map(c => <details key={`${job.id}:${c.conversation_id}`} className="saved-chat"><summary>관련 대화 보기 · {c.messages.length}개 메시지</summary><Transcript messages={c.messages}/><button className="text-button" disabled={busy || archived || c.status === 'interpreting'} onClick={() => onResume(c)}>이어서 대화하기</button></details>)}
    </> : <p>{jobs.length ? '작업 결과를 불러오고 있어요…' : '아직 설치 작업이 없습니다.'}</p>}</section></div>;
}
