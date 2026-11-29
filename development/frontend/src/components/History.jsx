import { useEffect, useState } from 'react';
import Transcript from './Transcript';
import { Monitor, CheckCircle2, Clock3 } from 'lucide-react';
import { api, date, label } from '../api';
export default function History({ archived, conversations, onResume, jobs, detail, selected, setSelected, busy, run, refresh, onDiscuss }) {
  const [chat, setChat] = useState(null);
  const chatId = selected?.startsWith('chat:') ? selected.slice(5) : null;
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
  if (!jobs.length && !conversations.length) return <section className="panel empty-state"><Clock3 size={36}/><h2>아직 작업이나 대화 내역이 없어요</h2><p>보낸 메시지와 설치 진행 상황이 여기에 저장됩니다.</p></section>;
  return <div className="history-layout"><section className="panel"><h2>최근 작업</h2><p className="muted">진행 중·확인 필요 작업 전체 · 완료 내역 최근 50개</p><div className="job-list">{jobs.map(j => <button key={j.id} className={!chatId && selectedJob?.id === j.id ? 'selected' : ''} onClick={() => setSelected(j.id)}><strong>{j.plan.profile.name}</strong><span>{j.summary.total}대 · {label(j.state)}{j.mode === 'mock' ? ' · 체험' : ''}</span><small>{date(j.created)}</small></button>)}</div>
      <h2>채팅 기록</h2><p className="muted">최근 대화 50개 · 보낸 메시지 자동 저장</p>
      <div className="job-list">{conversations.map(c => <button key={c.conversation_id} className={chatId === c.conversation_id ? 'selected' : ''} onClick={() => setSelected('chat:' + c.conversation_id)}>
        <strong>{c.title}</strong><span>{c.message_count}개 메시지{c.job_id ? ' · 설치 작업 연결됨' : ' · 대화'}</span>{c.updated_at && <small>{date(c.updated_at)}</small>}
      </button>)}</div></section>
    <section className="panel" aria-live="polite">{chatId ? chat?.conversation_id === chatId ? chat.error ? <p role="alert">{chat.error}</p> : <><h2>채팅 내역</h2><Transcript messages={chat.messages}/><button className="primary-button" disabled={busy || archived || chat.status === 'interpreting'} onClick={() => onResume(chat)}>이어서 대화하기</button>{chat.status === 'interpreting' && <p>답변을 준비하고 있어요…</p>}</> : <p>채팅 내역을 불러오고 있어요…</p> : job ? <><div className="panel-heading"><span className="section-icon"><CheckCircle2 size={22}/></span><h2>{job.plan.profile.name} 설치</h2><span className="status">{label(job.state)}</span></div>
      <p>{job.summary.completed} / {job.summary.total}대 처리됨 <span className="muted">· {job.mode === 'mock' ? `체험 결과 ${job.summary.mock_success}대 성공` : `${job.summary.real_success}대 설치 확인`}</span></p><progress value={job.summary.completed} max={job.summary.total} aria-label="PC 처리 진행률"/>
      <button className="secondary-button" disabled={busy || archived} onClick={() => onDiscuss(job)}>이 작업에 대해 물어보기</button>
      {job.conversations?.map(c => <details key={c.conversation_id} className="saved-chat" open><summary>채팅 내역 · {c.messages.length}개 메시지</summary><Transcript messages={c.messages}/><button className="text-button" disabled={busy || archived || c.status === 'interpreting'} onClick={() => onResume(c)}>이어서 대화하기</button></details>)}
      {job.results.map(result => <article className="result-card" key={result.device_id}><div className="panel-heading"><Monitor size={22}/><h3>{result.seat}번 PC</h3><span className={`status ${result.status}`}>{label(result.status)}</span></div><p>{result.detail.message || job.events.filter(e => e.device_id === result.device_id).at(-1)?.message || '시작을 기다리고 있습니다.'}</p>
        {result.status === 'needs_review' && <button className="secondary-button" disabled={busy} onClick={() => run(async () => { await api(`/jobs/${job.id}/devices/${result.device_id}/reconcile`, {}); await refresh(); })}>설치 상태 다시 확인</button>}
        <details><summary>자세한 결과</summary><p>버전: {result.detail.version || '미확인'}<br/>{job.plan.profile.engine === 'winget' ? `확인 방식: 패키지 ID·설치 목록 버전. 요청한 설치 범위: ${result.detail.scope_verified === true ? '제품 코드·버전 확인' : '미확인'}. 프로그램 실행 기능은 별도 확인.` : `예제: ${result.detail.example || '미확인'} / pip: ${result.detail.pip || '미확인'}`}<br/>학생 계정: 미검증</p><ol className="events">{job.events.filter(e => e.device_id === result.device_id).map(event => <li key={event.id}><small>{date(event.created)}</small><span>{event.message}</span></li>)}</ol></details></article>)}
    </> : <p>작업 결과를 불러오고 있어요…</p>}</section></div>;
}
