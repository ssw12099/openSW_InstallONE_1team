// Local mock UI only. Node's built-in WebSocket drives an isolated headless Edge.
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import { parseDeviceCsv } from './src/api.js';
import { withPage } from './ui-lifecycle.mjs';
assert.equal(parseDeviceCsv('1,00000000-0000-0000-0000-000000000001,192.168.1.5,22,lab,true')[0].approved_test_vm,true);
assert.throws(()=>parseDeviceCsv('1,uuid,ip,22,lab,yes'));
const endpoint = 'http://127.0.0.1:9223';
const liveAI = process.argv.includes('--live-ai');
const outputDir = process.env.INSTALLONE_UI_OUTPUT_DIR || '../runtime';
await fs.mkdir(outputDir, { recursive: true });
const accessUrl = 'http://127.0.0.1:8765/';
const apiHeaders = {};
const catalogResponse = await fetch(accessUrl + 'api/catalog');
assert.equal(catalogResponse.status, 200, 'Direct localhost access must work without credentials');
const catalog = await catalogResponse.json();
assert.equal(catalog.server.ai, liveAI ? 'haigpt' : 'mock', 'Live interpretation requires explicit --live-ai');
assert.equal(catalog.server.executor, 'mock', 'UI smoke refuses real execution');
await withPage(endpoint, accessUrl, async ({ send, errors }) => {
const evaluate=async expression => {const r=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw new Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
const wait=async expression => {for(let i=0;i<600;i++){if(await evaluate(`Boolean(${expression})`))return;await new Promise(r=>setTimeout(r,100));}throw new Error('Timed out: '+expression);};
const click=async text => evaluate(`(()=>{const b=[...document.querySelectorAll('button')].find(x=>x.textContent.trim()===${JSON.stringify(text)}&&!x.disabled);if(!b)throw new Error('Button missing: '+${JSON.stringify(text)});b.click()})()`);
const fill=async (selector,value) => evaluate(`(()=>{const el=document.querySelector(${JSON.stringify(selector)});if(!el)throw new Error('Input missing');const proto=el.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;Object.getOwnPropertyDescriptor(proto,'value').set.call(el,${JSON.stringify(value)});el.dispatchEvent(new Event('input',{bubbles:true}));})()`);
const shot=async name => {const result=await send('Page.captureScreenshot',{format:'png',captureBeyondViewport:true});await fs.writeFile(path.join(outputDir,(liveAI ? name.replace('ui-light','ui-haigpt') : name)+'.png'),Buffer.from(result.data,'base64'));};
  await send('Runtime.enable'); await send('Page.enable');
  await wait(`location.origin==='http://127.0.0.1:8765' && document.readyState==='complete'`);
  await evaluate(`localStorage.removeItem('installone-conversation');localStorage.setItem('installone-lab','demo');location.reload();`);
  await send('Emulation.setDeviceMetricsOverride',{width:1440,height:1050,deviceScaleFactor:1,mobile:false});
  await wait(`document.querySelector('#request') && document.querySelector('#lab').value==='demo'`);
  assert.equal(await evaluate("location.hash.includes('access')"), false, 'Direct URL needs no access fragment');
  assert.equal(await evaluate("(async()=> (await fetch('/api/catalog')).status)()"), 200, 'Direct access must not require a launch file');
  assert.match(await evaluate('document.body.innerText'),liveAI ? /실제 HaiGPT/ : /체험 모드/);
  if (liveAI) { await click('AI 연결 확인'); await wait(`document.querySelector('.ai-connected')`); }
  await shot('ui-light-desktop');
  await fill('#request','1번 Python 설치'); await click('보내기');
  await wait(`document.querySelector('.plan-box')`);
  const discarded = await evaluate(`(async()=> (await (await window.fetch('/api/conversations/'+localStorage.getItem('installone-conversation'))).json()))()`);
  await evaluate(`document.querySelector('button[aria-label="새 요청"]').click()`);
  await wait(`!document.querySelector('.plan-box') && !localStorage.getItem('installone-conversation') && document.querySelector('#request')`);
  const oldConfirmation = await evaluate(`(async()=>{
    const catalog = await (await window.fetch('/api/catalog')).json();
    return (await window.fetch('/api/plans/confirm', {method:'POST',headers:{'Content-Type':'application/json','X-InstallONE-Token':catalog.token},
      body:JSON.stringify({plan_id:${JSON.stringify(discarded.plan_id)},version:${discarded.plan_version}})})).status;
  })()`);
  assert.equal(oldConfirmation,409,'New request must invalidate the old plan on the server');

  await click('프로그램 관리'); await wait(`document.querySelector('input[placeholder="예: Git, Visual Studio Code, VLC"]')`);
  await fill('input[placeholder="예: Git, Visual Studio Code, VLC"]','Git'); await click('검색');
  await wait(`document.querySelector('.search-results button')`);
  await evaluate(`document.querySelector('.search-results button').click()`);
  await wait(`document.querySelector('.register-program')`);
  await fill('input[placeholder="예: 깃, 버전 관리 도구"]','깃'); await click('체험용으로 등록');
  await wait(`document.body.innerText.includes('Git을 등록했습니다')`);
  await fill('input[placeholder="예: 한글, SPSS, 학교 전용 프로그램"]','학교 전용 도구 UI 검사');
  await click('추가 요청 저장'); await wait(`document.querySelector('.request-list')?.innerText.includes('학교 전용 도구 UI 검사')`);
  await shot('ui-light-programs');
  await click('프로그램 설치'); await wait(`document.querySelector('#request')`);
  if (liveAI) {
    await fill('#request','내일 깃으로 수업한대. 준비 좀 부탁할게'); await click('보내기');
    await wait(`document.querySelector('.bubble.assistant') && ![...document.querySelectorAll('button')].find(b=>b.textContent.includes('처리 중'))`);
    assert.equal(await evaluate(`Boolean(document.querySelector('.plan-box'))`),false);
    await fill('#request','여기 네 대 전부 말하는 거야'); await click('보내기');
  } else { await fill('#request','1~4번 깃 설치해 줘'); await click('보내기'); }
  await wait(`document.querySelector('.plan-box')`);
  assert.match(await evaluate(`document.querySelector('.plan-summary').innerText`),/Git/);
  if (!liveAI) {
    await click('질문·수정하기'); await fill('#request','1~4번 깃 설치해 줘');
    await evaluate('location.reload()');
    await wait("document.querySelector('#request')?.value==='1~4번 깃 설치해 줘'");
    await click('보내기'); await wait("document.querySelector('.plan-box')");
  }
  if (liveAI) {
    await click('질문·수정하기'); await fill('#request','학생 계정으로 쓸 수 있다는 뜻이야? 일단 설명부터 해 줘'); await click('보내기');
    await wait(`!document.querySelector('.plan-box') && ![...document.querySelectorAll('button')].find(b=>b.textContent.includes('처리 중'))`);
    assert.equal(await evaluate(`(async()=> (await (await window.fetch('/api/conversations/'+localStorage.getItem('installone-conversation'))).json()).status)()`),'answer');
    await fill('#request','알겠어. 아까 말한 네 대에 깃 준비해줘'); await click('보내기');
    await wait(`document.querySelector('.plan-box')`);
  }
  await shot('ui-light-plan');
  await click('4대로 설치 체험하기');
  await wait(`document.querySelectorAll('.result-card').length===4 && !document.querySelector('.result-card')?.innerText.includes('시작을 기다리고')`);
  await wait(`document.body.innerText.includes('체험 결과 4대 성공')`);
  assert.match(await evaluate(`document.body.innerText`),/모의 신규 설치/);
  await shot('ui-light-results');
  const savedConversationId = await evaluate("localStorage.getItem('installone-conversation')");
  assert.ok(savedConversationId, 'Starting installation must retain its conversation');
  assert.ok(await evaluate("document.querySelector('.saved-chat .bubble.user')?.textContent.includes('깃')"));
  const jobsBeforeResume = (await (await fetch('http://127.0.0.1:8765/api/jobs')).json()).length;
  await evaluate('location.reload()');
  await wait("document.querySelectorAll('.result-card').length===4 && document.querySelector('.saved-chat .bubble.user')");
  await click('이 작업에 대해 물어보기');
  await wait("document.querySelector('.job-context') && document.querySelector('#request')");
  assert.equal(await evaluate("localStorage.getItem('installone-conversation')"), savedConversationId);
  await fill('#request', '다른 일을 마치고 이어서 확인할 질문');
  await click('PC 연결'); await click('프로그램 설치');
  await wait("document.querySelector('#request')?.value==='다른 일을 마치고 이어서 확인할 질문'");
  await evaluate('location.reload()');
  await wait("document.querySelector('#request')?.value==='다른 일을 마치고 이어서 확인할 질문' && document.querySelector('.job-context')");
  assert.equal((await (await fetch('http://127.0.0.1:8765/api/jobs')).json()).length, jobsBeforeResume, 'Returning must not reinstall');
  await shot('ui-chat-resumed');
  await click('작업 내역'); await wait("document.querySelector('.saved-chat')");
  await wait(`Array.from(document.querySelectorAll('.job-list button strong')).some(el=>el.textContent===${JSON.stringify(discarded.messages[0].content)})`);
  await evaluate(`Array.from(document.querySelectorAll('.job-list button')).find(b=>b.querySelector('strong')?.textContent===${JSON.stringify(discarded.messages[0].content)}).click()`);
  await wait("!document.querySelector('.result-card') && document.querySelector('.conversation .bubble.user')");
  await click('이어서 대화하기');
  await wait(`localStorage.getItem('installone-conversation')===${JSON.stringify(discarded.conversation_id)} && document.querySelector('#request')`);
  assert.equal(await evaluate("Boolean(document.querySelector('.plan-box'))"), false, 'Resuming a discarded plan must not revive it');
  await click('작업 내역');
  await evaluate("document.querySelector('.job-list button').click()");
  await wait("document.querySelectorAll('.result-card').length===4");
  if (catalog.server.executor === 'mock') {
    await click('이 작업에 대해 물어보기'); await wait(`document.querySelector('.job-context')`);
    await fill('#request','이제 학생들이 바로 쓸 수 있어? 새로 설치하라는 뜻은 아니야'); await click('보내기');
    await wait(`document.querySelector('.bubble.assistant') && ![...document.querySelectorAll('button')].find(b=>b.textContent.includes('처리 중'))`);
    const reply=await evaluate(`(async()=> (await (await window.fetch('/api/conversations/'+localStorage.getItem('installone-conversation'))).json()))()`);
    assert.equal(reply.status,liveAI ? 'answer' : 'clarify'); assert.ok(reply.job_id); assert.equal(reply.plan_id,undefined);
    if (liveAI) assert.match(reply.question,/모의|체험/);
    await shot('ui-light-help');
    await evaluate(`document.querySelector('button[aria-label="새 요청"]').click()`);
  }
  await click('PC 연결'); await wait(`document.body.innerText.includes('전체 연결 확인')`);
  const historyRequests = await evaluate(`performance.getEntriesByType('resource').filter(e=>new URL(e.name).pathname==='/api/jobs').length`);
  await click('전체 연결 확인');
  await wait(`document.body.innerText.includes('4 / 4대 점검됨') && [...document.querySelectorAll('button')].some(b=>b.textContent.includes('전체 연결 확인')&&!b.disabled)`);
  assert.equal(await evaluate(`performance.getEntriesByType('resource').filter(e=>new URL(e.name).pathname==='/api/jobs').length`),historyRequests,'Readiness must not reload job history');
  await click('연결 준비하기'); await shot('ui-light-connection');
  await click('프로그램 설치'); await wait(`document.querySelector('#request')`);
  await send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
  await wait(`innerWidth===390`);
  assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'),true,'Mobile overflow');
  assert.equal(await evaluate("[...document.querySelectorAll('.seat-row')].every(row=>{const boxes=[...row.children].map(e=>e.getBoundingClientRect());return boxes.every((box,i)=>i===0||box.left>=boxes[i-1].right-.5);})"),true,'Seat labels must not overlap');
  await shot('ui-light-mobile');
  const regression = {};
  const ax = await send('Accessibility.getFullAXTree');
  regression.unnamed_controls = ax.nodes.filter(n=>!n.ignored&&['button','textbox','combobox'].includes(n.role?.value)&&!n.name?.value).map(n=>n.role.value);
  regression.colors = await evaluate("(()=>{function bg(el){for(let e=el;e;e=e.parentElement){const c=getComputedStyle(e).backgroundColor;if(!c.endsWith(', 0)')&&c!=='transparent')return c;}return 'rgb(255,255,255)';}return [['heading','.page-heading h1+p',null],['placeholder','#request','::placeholder']].map(([name,selector,pseudo])=>{const el=document.querySelector(selector),s=getComputedStyle(el,pseudo);return {name,color:s.color,background:bg(el),fontSize:s.fontSize};});})()");
  const lum = color=>color.match(/[\d.]+/g).slice(0,3).map(Number).map(v=>v/255).map(v=>v<=0.04045?v/12.92:((v+0.055)/1.055)**2.4).reduce((sum,v,i)=>sum+v*[.2126,.7152,.0722][i],0);
  for (const item of regression.colors) { const a=lum(item.color),b=lum(item.background);item.contrast=(Math.max(a,b)+.05)/(Math.min(a,b)+.05);assert.ok(item.contrast>=4.5,item.name+' contrast'); }
  await send('Emulation.setDeviceMetricsOverride',{width:320,height:844,deviceScaleFactor:1,mobile:true});
  await evaluate('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))');
  regression.mobile320 = await evaluate('document.documentElement.scrollWidth');
  assert.ok(regression.mobile320<=320,'320px overflow');
  assert.deepEqual(regression.unnamed_controls,[]);
  assert.equal(await evaluate("[...document.querySelectorAll('.seat-row')].every(row=>{const boxes=[...row.children].map(e=>e.getBoundingClientRect());return boxes.every((box,i)=>i===0||box.left>=boxes[i-1].right-.5);})"),true,'Seat labels must not overlap');
  await shot('ui-fixed-320');
  if (!liveAI) {
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:1050,deviceScaleFactor:1,mobile:false});
    await fill('#request','1번 Python 설치'); await click('보내기'); await wait("document.querySelector('.plan-box')");
    const before = (await (await fetch('http://127.0.0.1:8765/api/jobs?summary=true',{headers:apiHeaders})).json()).length;
    await evaluate("window.auditOriginalFetch=window.fetch;window.auditDrop=true;window.fetch=async(...args)=>{const response=await window.auditOriginalFetch(...args);if(window.auditDrop&&new URL(args[0],location.origin).pathname==='/api/jobs'&&args[1]?.method==='POST'){window.auditDrop=false;throw new TypeError('audit response lost');}return response;}");
    await click('1대로 설치 체험하기'); await wait("document.querySelector('.error-box')?.innerText.includes('audit response lost')");
    await click('1대로 설치 체험하기'); await wait("document.querySelectorAll('.result-card').length===1 && document.body.innerText.includes('체험 결과 1대 성공')");
    await evaluate("window.fetch=window.auditOriginalFetch");
    const after = (await (await fetch('http://127.0.0.1:8765/api/jobs?summary=true',{headers:apiHeaders})).json()).length;
    assert.equal(after,before+1,'Recovery must not create a second installation');
    regression.lost_response_recovered = true;
    const response = await fetch('http://127.0.0.1:8765/api/labs',{method:'POST',headers:{...apiHeaders,'X-InstallONE-Token':catalog.token,'Content-Type':'application/json'},body:JSON.stringify({name:'<img src=x onerror=window.auditXss=1>'})});
    assert.equal(response.status,200);
    await evaluate("document.querySelector('button[aria-label=\"새로고침\"]').click()");
    await wait("document.querySelector('#lab').textContent.includes('<img')");
    assert.equal(await evaluate("window.auditXss===undefined && !document.querySelector('#lab img')"),true);
    regression.xss_escaped = true;
    await evaluate(`(async()=>{window.auditHistoryFetch=window.fetch;window.auditHistoryBase=(await (await window.fetch('/api/jobs')).json())[0];
      window.fetch=async(...args)=>{const u=new URL(args[0],location.origin);if(window.auditHistoryFixture&&u.pathname.startsWith('/api/jobs'))return new Response(JSON.stringify(u.pathname==='/api/jobs'?[window.auditHistoryFixture]:window.auditHistoryFixture),{headers:{'Content-Type':'application/json'}});return window.auditHistoryFetch(...args);};})()`);
    for (const [status, success, verified, message] of [
      ['needs_review',0,false,'설치기가 재부팅 필요를 보고했습니다. 자동 재부팅하지 않습니다.'],
      ['verification_failed',0,false,'설치 범위 미확인. 관리자 점검이 필요합니다.'],
      ['reused',1,true,'기존 설치 재사용. 요청한 설치 범위 확인.'],
    ]) {
      await evaluate(`(()=>{
        const j=structuredClone(window.auditHistoryBase);
        j.id='ui-safety-${status}';j.mode='ssh';j.state=${JSON.stringify(status==='needs_review'?'needs_review':'finished')};
        j.summary={total:1,completed:1,real_success:${success},mock_success:0};
        j.plan.profile=${JSON.stringify(catalog.profiles.find(p=>p.engine==='winget'))};
        j.results=[{...j.results[0],status:${JSON.stringify(status)},detail:{scope_verified:${verified},message:${JSON.stringify(message)}}}];
        j.events=[];window.auditHistoryFixture=j;
      })()`);
      await click('작업 내역');
      await evaluate(`document.querySelector('button[aria-label="새로고침"]').click()`);
      await wait(`document.querySelector('.job-list button')`);
      await evaluate(`document.querySelector('.job-list button').click()`);
      await wait(`document.querySelector('.result-card .status')?.classList.contains(${JSON.stringify(status)})`);
      assert.ok(await evaluate(`document.body.innerText.includes('${success}대 설치 확인')`));
      assert.ok(await evaluate(`document.querySelector('.result-card').textContent.includes(${JSON.stringify(message)})`));
      assert.equal(await evaluate(`document.querySelector('.result-card').textContent.includes('제품 코드·버전 확인')`),verified);
      await shot('ui-safety-'+status);
    }
    await evaluate('window.fetch=window.auditHistoryFetch');
    regression.safety_status_rendering = true;
    assert.equal(await evaluate("document.querySelectorAll('nav button').length"),4,'Management stays inside the workspace');
    await click('PC 연결'); await wait("document.querySelector('input[placeholder=\"예: 공학관 1224호\"]')");
    await fill('input[placeholder="예: 공학관 1224호"]', '공학관 1224호 UI 검사');
    await click('실습실 추가'); await wait("document.querySelector('#manual-connection') && document.body.innerText.includes('공학관 1224호 UI 검사')");
    const createdLab = await evaluate("document.querySelector('#lab').value");
    await click('실습실 관리');
    await wait("[...document.querySelectorAll('article.panel')].some(x=>x.querySelector('h2').textContent==='공학관 1224호 UI 검사')");
    regression.lab_control_spacing = [];
    for (const width of [1440, 1024, 768, 760, 390, 320]) {
      await send('Emulation.setDeviceMetricsOverride',{width,height:1050,deviceScaleFactor:1,mobile:width<768});
      await evaluate('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))');
      const spacing = await evaluate(`(()=>{
        const cards=[...document.querySelectorAll('article.panel')];
        return cards.map(card=>{
          const boxes=[...card.querySelectorAll('input,button')].map(el=>el.getBoundingClientRect());
          return boxes.every((a,i)=>boxes.slice(i+1).every(b=>Math.max(b.left-a.right,a.left-b.right,b.top-a.bottom,a.top-b.bottom)>=8));
        }).every(Boolean);
      })()`);
      await shot('ui-lab-spacing-'+width);
      assert.ok(spacing, `Lab inputs and buttons need a visible gap at ${width}px`);
      regression.lab_control_spacing.push(width);
    }
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:1050,deviceScaleFactor:1,mobile:false});
    await evaluate("document.querySelectorAll('article.panel').forEach(x=>{if(x.querySelector('h2').textContent==='공학관 1224호 UI 검사')x.id='lab-under-test'})");
    await fill('#lab-under-test input', '공학관 1224호 수정');
    await evaluate("document.querySelector('#lab-under-test button[type=submit]')?.click() || document.querySelector('#lab-under-test form button').click()");
    await wait("[...document.querySelectorAll('article.panel h2')].some(x=>x.textContent==='공학관 1224호 수정')");
    await evaluate("document.querySelectorAll('article.panel').forEach(x=>{if(x.querySelector('h2').textContent==='공학관 1224호 수정')x.id='lab-under-test'})");
    await evaluate("document.querySelector('#lab-under-test .primary-button').click()");
    await wait("document.querySelector('#manual-connection') && document.querySelector('#lab').value === " + JSON.stringify(createdLab));
    await click('실습실 관리'); await wait("document.querySelectorAll('article.panel').length > 0");
    await evaluate("window.auditConfirm=window.confirm;window.confirm=()=>false;[...document.querySelectorAll('article.panel')].find(x=>x.querySelector('h2').textContent==='공학관 1224호 수정').querySelector('.danger').click()");
    assert.ok((await (await fetch(accessUrl+'api/catalog')).json()).labs.some(l=>l.id===createdLab), 'Cancel keeps lab');
    await evaluate("window.confirm=()=>true;[...document.querySelectorAll('article.panel')].find(x=>x.querySelector('h2').textContent==='공학관 1224호 수정').querySelector('.danger').click()");
    await wait("![...document.querySelectorAll('article.panel h2')].some(x=>x.textContent==='공학관 1224호 수정')");
    await evaluate('window.confirm=window.auditConfirm');
    await click('작업 내역');
    await wait("document.querySelector('#lab optgroup')?.textContent.includes('공학관 1224호 수정 (삭제됨)')");
    await evaluate(`(()=>{const s=document.querySelector('#lab');s.value=${JSON.stringify(createdLab)};s.dispatchEvent(new Event('change',{bubbles:true}));})()`);
    await wait("document.body.innerText.includes('삭제한 실습실입니다')");
    await evaluate('location.reload()');
    await wait("document.body.innerText.includes('삭제한 실습실입니다')");
    await click('실습실 관리'); await wait("document.querySelector('article.panel h2')");
    assert.equal(await evaluate("!!document.querySelector('input[placeholder=\"예: 공학관 1224호\"]')"),false,'Management does not contain creation');
    await send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
    await evaluate('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))');
    assert.ok(await evaluate('document.documentElement.scrollWidth<=innerWidth'), 'Lab management mobile overflow');
    await shot('ui-lab-management');
    regression.lab_management = true;
    const remaining = (await (await fetch(accessUrl+'api/catalog')).json()).labs.length;
    await evaluate('window.confirm=()=>true');
    for (let count=remaining; count>0; count--) {
      await wait("document.querySelector('article.panel .danger:not(:disabled)')");
      await evaluate("document.querySelector('article.panel .danger').click()");
      await wait(`document.querySelectorAll('article.panel').length===${count-1}`);
    }
    await evaluate('window.confirm=window.auditConfirm');
    assert.equal((await (await fetch(accessUrl+'api/catalog')).json()).labs.length,0);
    await click('프로그램 설치');
    await wait("document.body.innerText.includes('먼저 실습실을 만들어 주세요')");
    assert.equal(await evaluate("!!document.querySelector('#request')"),false,'No chat dead end without a lab');
    assert.equal(await evaluate("!!document.querySelector('#lab')"),false,'Empty install page does not show a deleted lab selector');
    await evaluate('location.reload()');
    await wait("document.body.innerText.includes('먼저 실습실을 만들어 주세요')");
    assert.equal(await evaluate("[...document.querySelectorAll('button')].find(b=>b.textContent.trim()==='실습실 추가').disabled"),true,'Empty names are blocked');
    await send('Emulation.setDeviceMetricsOverride',{width:320,height:844,deviceScaleFactor:1,mobile:true});
    await evaluate('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))');
    assert.ok(await evaluate('document.documentElement.scrollWidth<=innerWidth'),'Empty install page mobile overflow');
    await shot('ui-empty-labs');
    await fill('input[placeholder="예: 공학관 1224호"]','공학관 1224호 다시 시작');
    await click('실습실 추가');
    await wait("document.querySelector('#manual-connection') && document.body.innerText.includes('공학관 1224호 다시 시작')");
    const recreated = (await (await fetch(accessUrl+'api/catalog')).json()).labs;
    assert.equal(recreated.length,1,'Create exactly one lab');
    assert.equal(await evaluate("document.querySelector('#lab').value"),recreated[0].id,'New lab selected for PC registration');
    await click('프로그램 설치'); await wait("document.querySelector('#request')");
    regression.empty_labs_recovery = true;
  }
  regression.runtime_errors = errors;
  await fs.writeFile(path.join(outputDir,'ui-regression.json'),JSON.stringify(regression,null,2));
  assert.deepEqual(errors,[]);
});
console.log(`UI smoke OK (${liveAI ? 'real HaiGPT, free-form clarification, mid-plan explanation, job discussion' : 'mock AI'}): catalog search/register, request queue, 4-PC Git mock install, bulk readiness, mobile 390px, no runtime errors; owned target closed.`);
