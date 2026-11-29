import { useState } from 'react';
import { ArrowRight, Sparkles, Check, Package, RotateCcw } from 'lucide-react';
import { api, scopeName } from '../api';
import Transcript from './Transcript';
export default function Conversation({ lab, profiles, conversation, setConversation, busy, run, onJob, onPrograms, job, refresh, onNew }) {
  const draftKey = 'installone-draft:' + lab + ':' + (conversation?.conversation_id || job?.id || 'new');
  const [text, setText] = useState(() => localStorage.getItem(draftKey) || '');
  function saveDraft(value) { setText(value); localStorage.setItem(draftKey, value); }
  function clearDraft() { setText(''); localStorage.removeItem(draftKey); }
  const [editing, setEditing] = useState(() => Boolean(localStorage.getItem(draftKey)));
  const plan = conversation?.status === 'ready' ? conversation.plan : null;
  async function reset() { await onNew(); clearDraft(); setEditing(false); }
  async function send(value) {
    await run(async () => {
      const response = await api('/conversations/turn', { text: value, lab_id: lab || null,
        conversation_id: conversation?.conversation_id || null, version: conversation?.version || 0, job_id: job?.id || conversation?.job_id || null });
      clearDraft(); setConversation(response); setEditing(false); localStorage.setItem('installone-conversation', response.conversation_id);
    });
  }
  function submit(event) { event.preventDefault(); send(text); }
  return <section className="panel request-panel" id="installation">
    <div className="panel-heading"><div className="section-icon"><Sparkles size={21}/></div><h2>{plan && !editing ? '설치할 내용을 확인해 주세요' : '무엇을 도와드릴까요?'}</h2>{(conversation || job) && <button className="icon-button" aria-label="새 요청" disabled={busy} onClick={() => run(reset)}><RotateCcw size={18}/></button>}</div>
    <p className="muted">{plan && !editing ? '프로그램과 대상 PC가 맞으면 아래 버튼을 누르세요.' : '원하는 작업이나 막힌 상황을 편하게 이야기해 주세요. 필요한 것만 여쭤볼게요.'}</p>
    {job && <div className="job-context"><strong>{job.plan.profile.name} · {job.results.length}대 {job.mode === 'mock' ? '체험 작업' : '설치 작업'}</strong><p>이 작업의 현재 결과를 함께 보고 있어요. 궁금한 점을 그대로 물어보세요.</p></div>}
    {!conversation && !job && <div className="suggestions"><span>예시로 시작</span>{profiles.slice(0,4).map(p => <button key={p.id} disabled={busy} onClick={() => saveDraft(`전체 PC에 ${p.name} 설치해 줘`)}><Package size={14}/>{p.name.replace(' 실습환경','')}</button>)}<button onClick={onPrograms}>+ 다른 프로그램</button></div>}
    {conversation?.messages?.length > 0 && <Transcript messages={conversation.messages}/>}
    {(!plan || editing) && <>
    <form onSubmit={submit}><label className="sr-only" htmlFor="request">요청이나 궁금한 점</label><textarea id="request" maxLength={1000} value={text} onChange={e => saveDraft(e.target.value)} placeholder={job ? '예: 아까 안 된 컴퓨터는 어떻게 해야 해요?' : conversation ? '답변, 질문, 바꾸고 싶은 내용을 자유롭게 적어 주세요' : '예: 내일 파이썬 수업인데 컴퓨터 네 대 좀 준비해 줄래요?'} disabled={busy}/>
      <div className="input-footer"><span>{lab ? '정해진 문장 형식은 없어요.' : '위에서 실습실을 먼저 선택해 주세요.'}</span><button className="primary-button" disabled={busy || !text.trim() || !lab}>{busy ? '처리 중…' : '보내기'}<ArrowRight size={17}/></button></div></form></>}
    {conversation?.status === 'ai_error' ? <button className="secondary-button" disabled={busy} onClick={() => send(conversation.messages.filter(m => m.role === 'user').at(-1).content)}>같은 요청 다시 보내기</button> : conversation?.status === 'unsupported' && <button className="text-button" onClick={onPrograms}>찾는 프로그램이 없나요? 추가 요청하기 <ArrowRight size={15}/></button>}
    {conversation?.status === 'answer' && job?.results.filter(r => r.status === 'needs_review').map(result => <button key={result.device_id} className="secondary-button" disabled={busy} onClick={() => run(async () => { await api(`/jobs/${job.id}/devices/${result.device_id}/reconcile`, {}); await refresh(); })}>{result.seat}번 설치 상태 다시 확인</button>)}
    {plan && !editing && <div className="plan-box"><div className="plan-title"><span className="section-icon"><Check size={20}/></span><h3>이 내용으로 준비할까요?</h3><button className="text-button" disabled={busy} onClick={() => setEditing(true)}>질문·수정하기</button></div>
      <div className="plan-summary"><div><small>설치할 프로그램</small><strong>{plan.profile.name}</strong><span>버전 {plan.profile.version}</span></div><div><small>설치할 PC</small><strong>{plan.devices.length}대</strong><span>{plan.devices.map(d => `${d.seat}번`).join(', ')}</span></div></div>
      <p className="scope-note">사용 범위: {scopeName(plan.profile.scope)}</p>
      <details><summary>설치·확인 방법 보기</summary><p>출처: {plan.profile.source}<br/>확인 기준: {plan.profile.reuse}<br/>{plan.profile.engine === 'winget' ? '설치 목록과 버전을 확인합니다. 실행 기능·실제 사용 범위·학생 계정은 별도 확인이 필요합니다.' : `실행 경로: ${plan.profile.executable}. 학생 계정 사용은 별도 확인이 필요합니다.`}</p></details>
      <button className="primary-button wide" disabled={busy} onClick={() => run(async () => {
        const ref = { plan_id: conversation.plan_id, version: conversation.plan_version };
        await api('/plans/confirm', ref); const response = await api('/jobs', ref); await onJob(response.job_id); clearDraft();
      })}>{busy ? '시작하는 중…' : plan.mode === 'mock' ? `${plan.devices.length}대로 설치 체험하기` : `${plan.devices.length}대에 설치 시작`}<ArrowRight size={18}/></button>
    </div>}
  </section>;
}
