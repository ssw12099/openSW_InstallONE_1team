import { useEffect, useRef, useState } from 'react';
import { ArrowRight, ArrowUp, Bot, Check, Code, Coffee, Cpu, GitBranch, Package, Plus, SquarePen, Terminal, LoaderCircle, CircleAlert } from 'lucide-react';
import { api, date, label, scopeName } from '../api';
import Transcript from './Transcript';
const STARTER_ICONS = [[/python/i, Terminal], [/arduino/i, Cpu], [/eclipse/i, Coffee], [/git/i, GitBranch], [/code/i, Code]];
const starterIcon = name => STARTER_ICONS.find(([pattern]) => pattern.test(name))?.[1] || Package;
export default function Conversation({ lab, profiles, devices, conversation, draft, setDraft, sendTurn, turnState, busy, run, onJob, onViewJob, onPrograms, job, refresh, onNew, aiMode }) {
  const inputRef = useRef(null);
  const [checking, setChecking] = useState(null);
  const draftKey = `${lab}:${conversation?.conversation_id || job?.id || 'new'}`;
  const text = draft?.key === draftKey ? draft.text : '';
  useEffect(() => {
    const input = inputRef.current;
    input.style.height = 'auto';
    input.style.height = `${Math.min(input.scrollHeight, 160)}px`;
  }, [text]);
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
  async function reset() { await onNew(); clearDraft(); }
  async function recheck(result) {
    const connection = result.status === 'connection_failed';
    const action = `${result.seat}번 ${connection ? '연결' : '설치 상태'} 확인`;
    setChecking(action);
    try {
      if (connection) {
        const original = job.plan.devices.find(d => d.id === result.device_id);
        if (!devices.some(d => d.id === result.device_id && d.device_uuid === original?.device_uuid)) throw new Error('이 작업의 PC와 현재 등록된 PC가 다릅니다. PC 연결에서 등록 정보를 확인해 주세요.');
        await api(`/devices/${result.device_id}/readiness`, {});
      } else {
        await api(`/jobs/${job.id}/devices/${result.device_id}/reconcile`, {});
        const deadline = Date.now() + 60000;
        while (Date.now() < deadline) {
          const current = await api(`/jobs/${job.id}`);
          if (current.results.find(r => r.device_id === result.device_id)?.status !== 'checking') break;
          await new Promise(resolve => setTimeout(resolve, 1000));
        }
      }
      await refresh();
      await sendTurn({ text: `${result.seat}번 ${connection ? '연결 다시 확인' : '설치 상태 다시 확인'}을 눌렀어. 이어서 현재 결과와 다음에 할 일을 알려줘.`, lab_id: lab,
        conversation_id: conversation?.conversation_id || null, version: conversation?.version || 0, job_id: job.id }, action);
    } finally { setChecking(null); }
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
  return <section className="panel request-panel chat-room" id="installation" aria-label="InstallONE 챗봇">
    <header className="chat-header"><span className="chat-avatar" aria-hidden="true"><Bot size={26}/></span><div><h2>InstallONE <span>{aiMode === 'mock' ? '체험' : 'AI'}</span></h2><p>설치부터 문제 해결까지, 함께 도와드릴게요.</p></div>{(conversation || job) && <button className="icon-button" aria-label="새 요청" title="새 대화 시작" disabled={busy || waiting} onClick={() => run(reset)}><SquarePen size={19}/></button>}</header>
    {job && <div className="job-context"><details><summary>{job.plan.profile.name} · {job.results.length}대 {job.mode === 'mock' ? '체험 작업' : '설치 작업'}</summary><p>{date(job.created)}에 시작한 작업</p><p>이 작업에 저장된 결과: {job.results.map(r => `${r.seat}번 ${label(r.status)}`).join(' · ')}</p><p>질문을 보내면 이후 같은 PC·프로그램의 작업 결과도 확인합니다. 저장된 기록을 읽으며, PC를 실시간 점검하거나 설정을 바꾸지는 않습니다.</p></details><button className="text-button" onClick={() => onViewJob(job.id)}>작업 결과 보기 <ArrowRight size={15}/></button></div>}
    <Transcript messages={messages.length ? messages : [{ role: 'assistant', content: job ? '이 작업에 대해 궁금한 점을 말씀해 주세요. 저장된 결과를 함께 보며 다음에 할 일을 찾아볼게요.' : '안녕하세요! InstallONE이에요.\n어떤 수업을 준비하고 계신가요? 필요한 프로그램이나 막힌 상황을 편하게 이야기해 주세요.' }]} pending={waiting} highlightLast={turnState?.status === 'complete'}>
    {!conversation && !job && <div className="suggestions chat-starters"><span>이렇게 시작해 보세요</span>{profiles.slice(0,5).map(p => { const Icon = starterIcon(p.name); return <button key={p.id} disabled={busy || waiting} onClick={() => { saveDraft(`전체 PC에 ${p.name} 설치해 줘`); inputRef.current.focus(); }}><Icon size={20} aria-hidden="true"/>{p.name.replace(' 실습환경','').replace('Visual Studio Code','VS Code')}</button>; })}<button className="more" onClick={onPrograms}><Plus size={20} aria-hidden="true"/>다른 프로그램</button></div>}
    {turnState?.status === 'error' && <div className="turn-feedback error" role="alert">답변을 받지 못했어요. 입력한 내용을 확인한 뒤 다시 보내 주세요.</div>}
    {job?.results.some(r => ['needs_review', 'checking'].includes(r.status)) && <div className="blocked-install" role="status">
      <h3><CircleAlert size={21} aria-hidden="true"/>이전 작업 확인이 먼저 필요해요</h3>
      <p>{job.plan.profile.name} 작업의 {job.results.filter(r => ['needs_review', 'checking'].includes(r.status)).map(r => `${r.seat}번`).join(', ')} PC는 완료 여부를 확인하기 전까지 다른 프로그램도 설치할 수 없어요.</p>
      <p>설치를 다시 실행하지 않습니다. 결과가 확인되면 새 설치를 진행할 수 있어요.</p>
    </div>}
    {conversation?.status === 'ai_error' ? <button className="secondary-button" disabled={busy} onClick={() => send(conversation.messages.filter(m => m.role === 'user').at(-1).content)}>같은 요청 다시 보내기</button> : conversation?.status === 'unsupported' && <button className="text-button" onClick={onPrograms}>찾는 프로그램이 없나요? 추가 요청하기 <ArrowRight size={15}/></button>}
    {job?.results.some(r => ['connection_failed', 'needs_review', 'verification_failed', 'checking'].includes(r.status)) && <div className="chat-checks">
      <p>여기서 확인하고 대화를 이어가세요. 조회 버튼은 설치를 다시 실행하지 않아요.</p>
      <div className="button-group">{job.results.filter(r => ['connection_failed', 'needs_review', 'verification_failed', 'checking'].includes(r.status)).map(result => <button key={result.device_id} className="secondary-button" disabled={busy || waiting || result.status === 'checking'} onClick={() => run(() => recheck(result))}>{result.seat}번 {result.status === 'connection_failed' ? '연결 다시 확인' : result.status === 'checking' ? '상태 확인 중…' : '설치 상태 다시 확인'}</button>)}</div>
      {checking && <p role="status"><LoaderCircle className="spinner" size={15}/> {checking} 중… 결과를 확인하고 이어서 안내할게요.</p>}
    </div>}
    {plan && !editing && !waiting && <div className="plan-box"><div className="plan-title"><span className="section-icon"><Check size={20}/></span><h3>이 내용으로 준비할까요?</h3><button className="text-button" disabled={busy} onClick={() => { setEditing(true); inputRef.current.focus(); }}>질문·수정하기</button></div>
      <div className="plan-summary"><div><small>설치할 프로그램</small><strong>{plan.profile.name}</strong><span>버전 {plan.profile.version}</span></div><div><small>설치할 PC</small><strong>{plan.devices.length}대</strong><span>{plan.devices.map(d => `${d.seat}번`).join(', ')}</span></div></div>
      <p className="scope-note">사용 범위: {scopeName(plan.profile.scope)}</p>
      {plan.profile.dependencies?.map(d => <p key={d.package_id}>먼저 준비: {d.name} {d.version} · {scopeName(d.scope)}</p>)}
      <details><summary>설치·확인 방법 보기</summary><p>출처: {plan.profile.source}<br/>확인 기준: {plan.profile.reuse}<br/>{plan.profile.engine === 'winget' ? '설치 목록과 버전을 확인합니다. 실행 기능·실제 사용 범위·학생 계정은 별도 확인이 필요합니다.' : `실행 경로: ${plan.profile.executable}. 학생 계정 사용은 별도 확인이 필요합니다.`}</p></details>
      <button className="primary-button wide" disabled={busy} onClick={() => run(async () => {
        const ref = { plan_id: conversation.plan_id, version: conversation.plan_version };
        await api('/plans/confirm', ref); const response = await api('/jobs', ref); await onJob(response.job_id); clearDraft();
      })}>{busy ? '시작하는 중…' : plan.mode === 'mock' ? `${plan.devices.length}대로 설치 체험하기` : `${plan.devices.length}대에 설치 시작`}<ArrowRight size={18}/></button>
    </div>}
    </Transcript>
    <div className="chat-compose-area">
      {job && (!plan || editing) && <div className="suggestions" aria-label="작업 상담 질문">
        {questions.map(([title, value]) => <button key={title} className={waiting && turnState?.action === title ? 'active-request' : ''} disabled={busy || waiting} onClick={() => send(value, title)}>{waiting && turnState?.action === title && <LoaderCircle className="spinner" size={15} aria-hidden="true"/>}{title}</button>)}
      </div>}
      <form className="chat-composer" onSubmit={submit}><label className="sr-only" htmlFor="request">요청이나 궁금한 점</label><textarea ref={inputRef} id="request" rows={1} aria-describedby="request-hint" maxLength={1000} value={text} onChange={e => saveDraft(e.target.value)} onKeyDown={handleKeyDown} placeholder={job ? '이 작업에 대해 궁금한 점을 물어보세요' : 'InstallONE에게 메시지 보내기…'} disabled={busy || waiting}/>
        <button className="primary-button" aria-label={waiting ? '답변 기다리는 중' : '보내기'} disabled={busy || waiting || !text.trim() || !lab}>{waiting ? <LoaderCircle className="spinner" size={19}/> : <ArrowUp size={20}/>}<span className="sr-only">보내기</span></button>
      </form>
      <div className="input-footer"><span id="request-hint">{lab ? 'Enter로 전송 · Shift+Enter로 줄바꿈' : '위에서 실습실을 먼저 선택해 주세요.'}</span><span>설치는 내용 확인 후 시작해요</span></div>
      {conversation?.ai_call && <details className="ai-response-info"><summary>최근 AI 응답 정보</summary><p>{conversation.ai_call.model} · {date(conversation.ai_call.completed_at)}<br/>{conversation.ai_call.usage.total_tokens != null ? `사용 토큰 ${conversation.ai_call.usage.total_tokens}개` : '제공된 토큰 사용량 없음'}{conversation.evidence_at && <><br/>저장된 기록 조회 시각: {date(conversation.evidence_at)} · PC 실시간 점검 시각은 아닙니다.</>}</p></details>}
    </div>
  </section>;
}
