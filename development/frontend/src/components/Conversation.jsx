import { ArrowRight, Sparkles, Check, Package, RotateCcw, LoaderCircle, CircleAlert } from 'lucide-react';
import { api, date, label, scopeName } from '../api';
import Transcript from './Transcript';
export default function Conversation({ lab, profiles, conversation, draft, setDraft, sendTurn, turnState, busy, run, onJob, onViewJob, onPrograms, job, refresh, onNew }) {
  const draftKey = `${lab}:${conversation?.conversation_id || job?.id || 'new'}`;
  const text = draft?.key === draftKey ? draft.text : '';
  const editing = draft?.key === draftKey && draft.editing;
  function saveDraft(value) { setDraft({ key: draftKey, text: value, editing }); }
  function clearDraft() { setDraft(null); }
  function setEditing(value) { setDraft(current => ({ key: draftKey, text: current?.key === draftKey ? current.text : '', editing: value })); }
  const plan = conversation?.status === 'ready' ? conversation.plan : null;
  const waiting = turnState?.status === 'pending' || conversation?.status === 'interpreting';
  const messages = [...(conversation?.messages || [])];
  if (turnState?.status === 'pending' && conversation?.status !== 'interpreting') messages.push({ role: 'user', content: turnState.text });
  const questions = [
    ['결과·원인 설명', '현재 결과와 실패 원인을 분석하고 다음에 할 일 한 가지만 알려줘. 확인된 사실과 추정은 구분해줘.'],
    ['다음 조치 안내', '안 된 PC를 해결하려면 지금 무엇부터 확인해야 해? 이미 한 조치와 최신 결과를 보고 안내해줘.'],
    ['비슷한 오류 비교', '같은 실습실의 최근 작업과 비교해서 비슷한 증상이라도 원인이 다른 경우를 구분해줘. 근거가 없으면 모른다고 말해줘.'],
    ['FAQ 초안 만들기', '이 문의와 작업 기록으로 다른 조교가 참고할 FAQ 초안을 작성해줘. 증상, 확인된 근거, 가능한 원인, 확인 순서, 해결 확인 기준을 구분해줘.'],
  ];
  async function reset() { await onNew(); clearDraft(); setEditing(false); }
  async function recheck(result) {
    await api(`/jobs/${job.id}/devices/${result.device_id}/reconcile`, {});
    await refresh();
    onViewJob(job.id);
  }
  async function send(value, action) {
    if (busy || waiting || !value.trim() || !lab) return;
    await run(async () => {
      await sendTurn({ text: value, lab_id: lab || null,
        conversation_id: conversation?.conversation_id || null, version: conversation?.version || 0, job_id: job?.id || conversation?.job_id || null }, action);
      clearDraft(); setEditing(false);
    });
  }
  function submit(event) { event.preventDefault(); send(text); }
  function handleKeyDown(event) {
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
    event.preventDefault();
    if (!event.repeat) event.currentTarget.form.requestSubmit();
  }
  return <section className="panel request-panel" id="installation">
    <div className="panel-heading"><div className="section-icon"><Sparkles size={21}/></div><h2>{plan && !editing ? '설치할 내용을 확인해 주세요' : '무엇을 도와드릴까요?'}</h2>{(conversation || job) && <button className="icon-button" aria-label="새 요청" disabled={busy} onClick={() => run(reset)}><RotateCcw size={18}/></button>}</div>
    <p className="muted">{plan && !editing ? '프로그램과 대상 PC가 맞으면 아래 버튼을 누르세요.' : '원하는 작업이나 막힌 상황을 편하게 이야기해 주세요. 필요한 것만 여쭤볼게요.'}</p>
    {job && <div className="job-context"><strong>{job.plan.profile.name} · {job.results.length}대 {job.mode === 'mock' ? '체험 작업' : '설치 작업'}</strong><p>{date(job.created)}에 시작한 작업</p><p>이 작업에 저장된 결과: {job.results.map(r => `${r.seat}번 ${label(r.status)}`).join(' · ')}</p><button className="secondary-button" onClick={() => onViewJob(job.id)}>작업 결과 보기 <ArrowRight size={17}/></button><p>질문을 보내면 이후 같은 PC·프로그램의 작업 결과도 확인합니다. 저장된 기록을 읽으며, PC를 실시간 점검하거나 설정을 바꾸지는 않습니다.</p></div>}
    {!conversation && !job && <div className="suggestions"><span>예시로 시작</span>{profiles.slice(0,5).map(p => <button key={p.id} disabled={busy} onClick={() => saveDraft(`전체 PC에 ${p.name} 설치해 줘`)}><Package size={14}/>{p.name.replace(' 실습환경','')}</button>)}<button onClick={onPrograms}>+ 다른 프로그램</button></div>}
    {(messages.length > 0 || waiting) && <Transcript messages={messages} pending={waiting} highlightLast={turnState?.status === 'complete'}/>}
    {conversation?.ai_call && <details className="ai-response-info"><summary>최근 AI 응답 정보</summary><p>{conversation.ai_call.model} · {date(conversation.ai_call.completed_at)}<br/>{conversation.ai_call.usage.total_tokens != null ? `사용 토큰 ${conversation.ai_call.usage.total_tokens}개` : '제공된 토큰 사용량 없음'}{conversation.evidence_at && <><br/>저장된 기록 조회 시각: {date(conversation.evidence_at)} · PC 실시간 점검 시각은 아닙니다.</>}</p></details>}
    {(waiting || turnState?.status === 'error') && <div className={`turn-feedback ${waiting ? 'pending' : 'error'}`} role="status" aria-live="polite" aria-atomic="true">
      {waiting ? <><LoaderCircle className="spinner" size={19} aria-hidden="true"/><div><strong>{turnState?.action || 'AI 답변'} 처리 중…</strong><p>답변을 기다리고 있어요. 다시 누르지 않아도 됩니다.</p></div></> : <span>답변을 받지 못했어요. 오류 내용을 확인한 뒤 다시 보내 주세요.</span>}
    </div>}
    {job?.results.some(r => ['needs_review', 'checking'].includes(r.status)) && <div className="blocked-install" role="status">
      <h3><CircleAlert size={21} aria-hidden="true"/>이전 작업 확인이 먼저 필요해요</h3>
      <p>{job.plan.profile.name} 작업의 {job.results.filter(r => ['needs_review', 'checking'].includes(r.status)).map(r => `${r.seat}번`).join(', ')} PC는 완료 여부를 확인하기 전까지 다른 프로그램도 설치할 수 없어요.</p>
      {job.results.filter(r => ['needs_review', 'checking'].includes(r.status)).map(result => <button key={result.device_id} className="primary-button" disabled={busy || result.status === 'checking'} onClick={() => run(() => recheck(result))}>{result.status === 'checking' ? `${result.seat}번 상태 확인 중…` : `${result.seat}번 설치 상태 다시 확인`}</button>)}
      <p>설치를 다시 실행하지 않습니다. 결과가 확인되면 새 설치를 진행할 수 있어요.</p>
    </div>}
    {job && (!plan || editing) && <div className="suggestions" aria-label="작업 상담 질문">
      {questions.map(([title, value]) => <button key={title} className={waiting && turnState?.action === title ? 'active-request' : ''} disabled={busy || waiting} onClick={() => send(value, title)}>{waiting && turnState?.action === title && <LoaderCircle className="spinner" size={15} aria-hidden="true"/>}{title}</button>)}
    </div>}
    {(!plan || editing) && <>
    <form onSubmit={submit}><label className="sr-only" htmlFor="request">요청이나 궁금한 점</label><textarea id="request" aria-describedby="request-hint" maxLength={1000} value={text} onChange={e => saveDraft(e.target.value)} onKeyDown={handleKeyDown} placeholder={job ? '예: 아까 안 된 컴퓨터는 어떻게 해야 해요?' : conversation ? '답변, 질문, 바꾸고 싶은 내용을 자유롭게 적어 주세요' : '예: 내일 파이썬 수업인데 컴퓨터 네 대 좀 준비해 줄래요?'} disabled={busy}/>
      <div className="input-footer"><span id="request-hint">{lab ? 'Enter로 전송 · Shift+Enter로 줄바꿈' : '위에서 실습실을 먼저 선택해 주세요.'}</span><button className="primary-button" disabled={busy || !text.trim() || !lab}>{busy ? '처리 중…' : '보내기'}<ArrowRight size={17}/></button></div></form></>}
    {conversation?.status === 'ai_error' ? <button className="secondary-button" disabled={busy} onClick={() => send(conversation.messages.filter(m => m.role === 'user').at(-1).content)}>같은 요청 다시 보내기</button> : conversation?.status === 'unsupported' && <button className="text-button" onClick={onPrograms}>찾는 프로그램이 없나요? 추가 요청하기 <ArrowRight size={15}/></button>}
    {conversation?.status === 'answer' && job?.results.filter(r => r.status === 'verification_failed').map(result => <button key={result.device_id} className="secondary-button" disabled={busy} title="프로그램을 다시 설치하지 않고 현재 설치 상태만 조회합니다." onClick={() => run(() => recheck(result))}>{result.seat}번 설치 상태 다시 확인</button>)}
    {plan && !editing && <div className="plan-box"><div className="plan-title"><span className="section-icon"><Check size={20}/></span><h3>이 내용으로 준비할까요?</h3><button className="text-button" disabled={busy} onClick={() => setEditing(true)}>질문·수정하기</button></div>
      <div className="plan-summary"><div><small>설치할 프로그램</small><strong>{plan.profile.name}</strong><span>버전 {plan.profile.version}</span></div><div><small>설치할 PC</small><strong>{plan.devices.length}대</strong><span>{plan.devices.map(d => `${d.seat}번`).join(', ')}</span></div></div>
      <p className="scope-note">사용 범위: {scopeName(plan.profile.scope)}</p>
      {plan.profile.dependencies?.map(d => <p key={d.package_id}>먼저 준비: {d.name} {d.version} · {scopeName(d.scope)}</p>)}
      <details><summary>설치·확인 방법 보기</summary><p>출처: {plan.profile.source}<br/>확인 기준: {plan.profile.reuse}<br/>{plan.profile.engine === 'winget' ? '설치 목록과 버전을 확인합니다. 실행 기능·실제 사용 범위·학생 계정은 별도 확인이 필요합니다.' : `실행 경로: ${plan.profile.executable}. 학생 계정 사용은 별도 확인이 필요합니다.`}</p></details>
      <button className="primary-button wide" disabled={busy} onClick={() => run(async () => {
        const ref = { plan_id: conversation.plan_id, version: conversation.plan_version };
        await api('/plans/confirm', ref); const response = await api('/jobs', ref); await onJob(response.job_id); clearDraft();
      })}>{busy ? '시작하는 중…' : plan.mode === 'mock' ? `${plan.devices.length}대로 설치 체험하기` : `${plan.devices.length}대에 설치 시작`}<ArrowRight size={18}/></button>
    </div>}
  </section>;
}
