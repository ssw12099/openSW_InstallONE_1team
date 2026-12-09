// Local mock UI only. Node's built-in WebSocket drives an isolated headless Edge.
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import { parseDeviceCsv } from './src/api.js';
import { withPage } from './ui-lifecycle.mjs';
assert.equal(parseDeviceCsv('1,00000000-0000-0000-0000-000000000001,192.168.1.5,22,lab,true')[0].approved_test_vm,true);
assert.throws(()=>parseDeviceCsv('1,uuid,ip,22,lab,yes'));
const endpoint = `http://127.0.0.1:${process.env.INSTALLONE_CDP_PORT || 9223}`;
const liveAI = process.argv.includes('--live-ai');
const outputDir = process.env.INSTALLONE_UI_OUTPUT_DIR || '../runtime';
await fs.mkdir(outputDir, { recursive: true });
const origin = `http://127.0.0.1:${process.env.INSTALLONE_UI_PORT || 8765}`;
const accessUrl = origin + '/';
const apiHeaders = {};
const password = process.env.INSTALLONE_UI_PASSWORD;
assert.ok(password, 'Use the isolated smoke runner with a temporary operator');
if (process.env.INSTALLONE_UI_SETUP) {
  await withPage(endpoint, accessUrl + '#setup=' + process.env.INSTALLONE_UI_SETUP, async ({send, errors}) => {
    const evaluate = async expression => { const r = await send('Runtime.evaluate', {expression, returnByValue:true, awaitPromise:true}); if (r.exceptionDetails) throw new Error('Setup UI script failed'); return r.result.value; };
    const wait = async expression => { for (let n=0;n<150;n++) { if (await evaluate(expression)) return; await new Promise(resolve=>setTimeout(resolve,100)); } throw new Error('Setup UI did not become ready'); };
    await send('Runtime.enable'); await send('Page.enable');
    await wait(`!!document.querySelector('#operator-confirmation')`);
    assert.equal(await evaluate('location.hash'), '', 'Setup capability must be removed from address/history');
    await send('Emulation.setDeviceMetricsOverride', {width:390,height:844,deviceScaleFactor:1,mobile:true});
    assert.ok(await evaluate('document.documentElement.scrollWidth<=innerWidth'));
    const shot = await send('Page.captureScreenshot', {format:'png',captureBeyondViewport:true});
    await fs.writeFile(path.join(outputDir, 'ui-first-setup.png'), Buffer.from(shot.data,'base64'));
    await evaluate(`for (const id of ['operator-password','operator-confirmation']) { const el=document.getElementById(id); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,${JSON.stringify(password)}); el.dispatchEvent(new Event('input',{bubbles:true})); }`);
    await wait(`!document.querySelector('button[type=submit]').disabled`);
    await evaluate(`document.querySelector('button[type=submit]').click()`);
    await wait(`!!document.querySelector('#request')`);
    await evaluate('location.reload()');
    await wait(`!!document.querySelector('#request')`);
    await evaluate(`[...document.querySelectorAll('button')].find(b=>b.textContent.trim()==='로그아웃').click()`);
    await wait(`!!document.querySelector('#operator-password')`);
    assert.deepEqual(errors,[]);
  });
}
assert.equal((await fetch(accessUrl + 'api/catalog')).status, 401, 'Anonymous API access must be denied');
const authStatus = await (await fetch(accessUrl + 'api/auth/status')).json();
const authResponse = await fetch(accessUrl + 'api/auth/login', {method:'POST',
  headers:{'Content-Type':'application/json','X-InstallONE-Token':authStatus.token}, body:JSON.stringify({password})});
assert.equal(authResponse.status, 200);
apiHeaders.Cookie = authResponse.headers.get('set-cookie').split(';')[0];
const catalogResponse = await fetch(accessUrl + 'api/catalog', {headers:apiHeaders});
assert.equal(catalogResponse.status, 200, 'Authenticated operator access');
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
  await wait(`location.origin===${JSON.stringify(origin)} && document.readyState==='complete'`);
  await evaluate(`localStorage.removeItem('installone-conversation');localStorage.setItem('installone-lab','demo');location.reload();`);
  await send('Emulation.setDeviceMetricsOverride',{width:1440,height:1050,deviceScaleFactor:1,mobile:false});
  await wait(`document.querySelector('#operator-password')`);
  await shot('ui-operator-login');
  await fill('#operator-password', password); await click('로그인');
  await wait(`document.querySelector('#request') && document.querySelector('#lab').value==='demo'`);
  assert.equal(await evaluate("location.hash.includes('access')"), false, 'Direct URL needs no access fragment');
  assert.equal(await evaluate("(async()=> (await fetch('/api/catalog')).status)()"), 200, 'Direct access must not require a launch file');
  assert.match(await evaluate('document.body.innerText'),liveAI ? /실제 HaiGPT/ : /체험 모드/);
  if (liveAI) { await click('AI 연결 확인'); await wait(`document.querySelector('.ai-connected')`); }
  await shot('ui-light-desktop');
  assert.equal(await evaluate("!!document.querySelector('.chat-header .chat-avatar svg') && !!document.querySelector('.bubble.assistant .chat-avatar svg')"), true, 'Chat header and assistant have avatars');
  assert.match(await evaluate("document.querySelector('.chat-header').textContent"), liveAI ? /AI/ : /체험/);
  assert.equal(await evaluate("!!document.querySelector('.seat-map-panel')"), false, 'Seat map starts closed');
  await click('좌석 배치도 열기');
  await wait("document.querySelector('.seat-map-panel')");
  await evaluate("document.querySelector('[aria-label=\"좌석 배치도 닫기\"]').click()");
  await wait("!document.querySelector('.seat-map-panel')");
  await evaluate('location.reload()');
  await wait("document.querySelector('#request') && !document.querySelector('.seat-map-panel')");
  await click('좌석 배치도 열기');
  await wait("document.querySelector('.seat-map-panel')");
  for (const width of [1440, 390]) {
    await send('Emulation.setDeviceMetricsOverride',{width,height:1050,deviceScaleFactor:1,mobile:width<760});
    await evaluate("document.querySelector('.seat-map-panel').scrollIntoView({block:'start'})");
    assert.ok(await evaluate('document.documentElement.scrollWidth<=innerWidth'), 'Seat map close button must fit');
    await shot(`ui-seat-map-${width}`);
  }
  await send('Emulation.setDeviceMetricsOverride',{width:1440,height:1050,deviceScaleFactor:1,mobile:false});
  await evaluate(`window.keyboardFetch=window.fetch; window.keyboardRequests=0;
    window.fetch=(url,options)=>{if(String(url).endsWith('/api/conversations/turn') && options?.method==='POST') window.keyboardRequests++; return window.keyboardFetch(url,options);};`);
  for (const value of ['', '   ']) {
    await fill('#request', value);
    await evaluate(`document.querySelector('#request').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true}))`);
  }
  await fill('#request', '한글 입력');
  for (const flags of [{isComposing:true}, {keyCode:229}, {repeat:true}]) {
    await evaluate(`document.querySelector('#request').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true,...${JSON.stringify(flags)}}))`);
  }
  assert.equal(await evaluate('window.keyboardRequests'), 0, 'Empty text, IME confirmation and held Enter must not send');
  await evaluate(`const input=document.querySelector('#request'); input.focus(); input.setSelectionRange(input.value.length,input.value.length)`);
  await send('Input.dispatchKeyEvent',{type:'keyDown',key:'Enter',code:'Enter',windowsVirtualKeyCode:13,modifiers:8,text:'\r'});
  await send('Input.dispatchKeyEvent',{type:'keyUp',key:'Enter',code:'Enter',windowsVirtualKeyCode:13,modifiers:8});
  assert.equal(await evaluate(`document.querySelector('#request').value`), '한글 입력\n', 'Shift+Enter must insert a newline');
  assert.equal(await evaluate('window.keyboardRequests'), 0);
  assert.match(await evaluate(`document.querySelector('#request-hint').textContent`), /Shift\+Enter/);
  await fill('#request', Array(12).fill('여러 줄로 작성하는 질문').join('\n'));
  await wait("document.querySelector('#request').clientHeight>=140");
  assert.ok(await evaluate("document.querySelector('#request').offsetHeight<=160 && document.querySelector('#request').scrollHeight>document.querySelector('#request').clientHeight"), 'Long drafts grow within a bounded, scrollable composer');
  await fill('#request','1번 Python 설치');
  await send('Input.dispatchKeyEvent',{type:'keyDown',key:'Enter',code:'Enter',windowsVirtualKeyCode:13,text:'\r'});
  await send('Input.dispatchKeyEvent',{type:'keyUp',key:'Enter',code:'Enter',windowsVirtualKeyCode:13});
  await wait(`document.querySelector('.plan-box')`);
  assert.equal(await evaluate('window.keyboardRequests'), 1, 'Enter must send exactly once');
  await evaluate('window.fetch=window.keyboardFetch; delete window.keyboardFetch');
  const discarded = await evaluate(`(async()=> (await (await window.fetch('/api/conversations/'+localStorage.getItem('installone-conversation'))).json()))()`);
  await evaluate(`document.querySelector('button[aria-label="새 요청"]').click()`);
  await wait(`!document.querySelector('.plan-box') && !localStorage.getItem('installone-conversation') && document.querySelector('#request')`);
  const oldConfirmation = await evaluate(`(async()=>{
    const catalog = await (await window.fetch('/api/catalog')).json();
    return (await window.fetch('/api/plans/confirm', {method:'POST',headers:{'Content-Type':'application/json','X-InstallONE-Token':catalog.token},
      body:JSON.stringify({plan_id:${JSON.stringify(discarded.plan_id)},version:${discarded.plan_version}})})).status;
  })()`);
  assert.equal(oldConfirmation,409,'New request must invalidate the old plan on the server');

  await click('다른 프로그램');
  await wait("document.activeElement.id === 'program-search-heading'");
  const searchTop = await evaluate('document.activeElement.getBoundingClientRect().top');
  assert.ok(await evaluate('scrollY > 0') && searchTop >= -1 && searchTop < 420, `Search heading is near the top of the viewport (${searchTop}px)`);
  await wait(`document.querySelector('input[placeholder="예: Git, Visual Studio Code, VLC"]')`);
  const defaultCards = await evaluate(`[...document.querySelectorAll('.program-card')].map(el=>el.innerText)`);
  assert.equal(defaultCards.length, 5, 'Five defaults must exist before any search or registration');
  for (const name of ['Python 실습환경', 'Git', 'Visual Studio Code', 'Eclipse (JDK 21)', 'Arduino IDE']) {
    assert.ok(defaultCards.some(text=>text.includes(name) && text.includes('기본 제공')), `Missing default: ${name}`);
  }
  assert.ok(defaultCards.some(text=>text.includes('함께 설치: Eclipse Temurin JDK 21')));
  await shot('ui-default-programs');
  assert.equal(await evaluate(`document.querySelectorAll('#program-guide article').length`), 3);
  await click('안내 접기');
  assert.equal(await evaluate(`Boolean(document.querySelector('#program-guide'))`), false);
  assert.equal(await evaluate(`document.querySelector('button[aria-controls="program-guide"]').getAttribute('aria-expanded')`), 'false');
  assert.match(await evaluate('document.body.innerText'), /PC에 이미 설치된 프로그램을 가져오거나 복사하는 기능은 아니에요/);
  await click('사용 방법 보기');
  await wait(`document.querySelector('#program-guide')`);
  for (const width of [1440, 390, 320]) {
    await send('Emulation.setDeviceMetricsOverride',{width,height:1050,deviceScaleFactor:1,mobile:width<760});
    await evaluate(`document.querySelector('#program-guide').scrollIntoView({block:'start'})`);
    assert.ok(await evaluate('document.documentElement.scrollWidth') <= width, `Program guide overflow at ${width}px`);
    await shot(`ui-program-guide-${width}`);
  }
  await send('Emulation.setDeviceMetricsOverride',{width:1440,height:1050,deviceScaleFactor:1,mobile:false});
  await click('PC 연결로 이동');
  await wait(`document.querySelector('h1').textContent==='PC 연결'`);
  await click('연결 준비하기');
  await wait(`document.body.innerText.includes('EXE에서 연결 준비')`);
  assert.equal(await evaluate(`Boolean(document.querySelector('.access-keys'))`), false);
  assert.equal(await evaluate(`[...document.querySelectorAll('button')].some(b=>b.textContent.includes('새 키 만들기') || b.textContent.includes('회수 도구'))`), false);
  // Browser-only enrollment fixtures: the server remains mock and no target PC is contacted.
  await evaluate(`window.enrollmentFetch=window.fetch; window.enrollmentCalls=0;
    window.fetch=async(url,options)=>{
      if(String(url).endsWith('/enroll')) { window.enrollmentCalls++; return new Promise(resolve=>window.finishEnrollment=resolve); }
      const response=await window.enrollmentFetch(url,options);
      if(String(url).endsWith('/api/catalog')) {
        if(window.failEnrollmentRefresh) return new Response(JSON.stringify({detail:'목록 갱신 실패'}),{status:500});
        const data=await response.json(); data.server.executor='ssh'; return new Response(JSON.stringify(data));
      }
      return response;
    };
    document.querySelector('button[aria-label="새로고침"]').click();`);
  await wait(`!document.querySelector('input[type=file][accept=".json"]').disabled`);
  const upload = async text => {
    await evaluate(`(()=>{const files=new DataTransfer(); files.items.add(new File([${JSON.stringify(text)}],'pc-test.json',{type:'application/json'}));
      const input=document.querySelector('input[type=file][accept=".json"]'); input.files=files.files; input.dispatchEvent(new Event('change',{bubbles:true}));})()`);
  };
  await upload('{invalid json');
  await wait(`document.querySelector('#registration-result[role=alert]')===document.activeElement`);
  for (const failRefresh of [false, true]) {
    await upload(JSON.stringify({seat:1,host:'192.168.0.16',device_uuid:catalog.devices[0].device_uuid}));
    await wait(`document.querySelector('.import-preview input')`);
    await evaluate(`document.querySelector('.import-preview input').click(); document.querySelector('.import-preview button').scrollIntoView({block:'center'});`);
    await click('선택한 실습실에 1대 등록');
    await wait(`document.querySelector('.import-preview button')?.textContent==='등록 중…'`);
    assert.equal(await evaluate(`document.querySelector('.import-preview button').disabled`),true);
    if (!failRefresh) {
      await evaluate(`window.finishEnrollment(new Response(JSON.stringify({detail:'등록 파일의 관리 PC 키가 이 관리 PC에 없습니다.'}),{status:400}))`);
      await wait(`document.querySelector('#registration-result[role=alert]')===document.activeElement`);
      await wait(`(()=>{const r=document.querySelector('#registration-result').getBoundingClientRect();return r.top>=0&&r.bottom<=innerHeight})()`);
      assert.match(await evaluate(`document.querySelector('#registration-result').textContent`),/관리 PC 키/);
      assert.equal(await evaluate(`document.querySelector('.import-preview input').checked`),true,'Failed registration must allow retry');
      await shot('ui-registration-error');
      await click('선택한 실습실에 1대 등록');
      await wait(`document.querySelector('.import-preview button')?.textContent==='등록 중…'`);
    }
    await evaluate(`window.failEnrollmentRefresh=${failRefresh}; window.finishEnrollment(new Response('{}'))`);
    await wait(`!document.querySelector('.import-preview') && document.querySelector('#registration-result')===document.activeElement && document.querySelector('#registration-result').textContent.includes(${JSON.stringify(failRefresh ? '등록은 완료했지만' : '등록 완료 · 연결 확인 1대')})`);
  }
  assert.equal(await evaluate('window.enrollmentCalls'),3,'One failure, one retry and one saved registration with refresh failure');
  await evaluate(`window.fetch=window.enrollmentFetch; delete window.enrollmentFetch; document.querySelector('button[aria-label="새로고침"]').click()`);
  await wait(`document.querySelector('input[type=file][accept=".json"]').disabled`);
  await click('모니터링');
  await wait(`document.querySelectorAll('.monitoring-card').length===4`);
  assert.equal(await evaluate(`document.querySelectorAll('.monitoring-card input[type=checkbox]').length`), 0);
  assert.equal(await evaluate(`document.querySelectorAll('.monitoring-card .monitor-start-button').length`), 4);
  assert.match(await evaluate(`document.querySelector('.monitoring-summary').textContent`), /모니터링 수신 기능이 비활성화/);
  assert.equal(await evaluate(`Array.from(document.querySelectorAll('.monitoring-card')).every(card => card.querySelector('.monitor-status')?.textContent === '미연결' && card.textContent.includes('화면 수신 없음'))`), true);
  assert.equal(await evaluate(`document.querySelectorAll('.monitoring-screen img, .monitoring-screen video').length`), 0, 'Placeholder must not imply a live feed');
  for (const width of [1440, 390, 320]) {
    await send('Emulation.setDeviceMetricsOverride',{width,height:1050,deviceScaleFactor:1,mobile:width<760});
    assert.ok(await evaluate('document.documentElement.scrollWidth') <= width, `Monitoring overflow at ${width}px`);
    await shot(`ui-monitoring-${width}`);
  }
  await send('Emulation.setDeviceMetricsOverride',{width:1440,height:1050,deviceScaleFactor:1,mobile:false});
  await click('프로그램 관리'); await wait(`document.querySelector('#program-guide')`);
  await click('프로그램 설치로 이동');
  await wait(`document.querySelector('#request')`);
  await click('프로그램 관리'); await wait(`document.querySelector('#program-guide')`);
  await fill('input[placeholder="예: Git, Visual Studio Code, VLC"]','Git'); await click('검색');
  await wait(`document.querySelector('.search-results button')`);
  await evaluate(`document.querySelector('.search-results button').click()`);
  await wait(`document.querySelector('.register-program')`);
  await fill('input[placeholder="예: 깃, 버전 관리 도구"]','깃'); await click('체험용으로 등록');
  await wait(`document.body.innerText.includes('Git을 등록했습니다')`);
  await wait(`document.querySelector('select[aria-label="Git 배포 버전"]')?.selectedOptions.length === 1`);
  await fill('input[placeholder="예: 한글, SPSS, 학교 전용 프로그램"]','학교 전용 도구 UI 검사');
  await click('추가 요청 저장'); await wait(`document.querySelector('.request-list')?.innerText.includes('학교 전용 도구 UI 검사')`);
  await shot('ui-light-programs');
  await click('프로그램 설치'); await wait(`document.querySelector('#request')`);
  if (liveAI) {
    await fill('#request','내일 깃으로 수업한대. 준비 좀 부탁할게'); await click('보내기');
    await wait(`document.querySelector('.bubble.assistant') && !document.querySelector('.pending-answer')`);
    assert.equal(await evaluate(`Boolean(document.querySelector('.plan-box'))`),false);
    await fill('#request','여기 네 대 전부 말하는 거야'); await click('보내기');
  } else { await fill('#request','1~4번 깃 설치해 줘'); await click('보내기'); }
  await wait(`document.querySelector('.plan-box')`);
  assert.match(await evaluate(`document.querySelector('.plan-summary').innerText`),/Git/);
  assert.ok(await evaluate("document.querySelector('.conversation').contains(document.querySelector('.plan-box')) && !document.querySelector('#request').disabled"), 'Plan stays in the conversation with the composer available');
  assert.ok(await evaluate("!!document.querySelector('.bubble.user .chat-avatar svg')"), 'User messages have their own avatar');
  if (!liveAI) {
    await click('질문·수정하기'); await fill('#request','1~4번 깃 설치해 줘');
    assert.equal(await evaluate("Object.keys(localStorage).some(key=>key.startsWith('installone-draft:'))"), false, 'Unsent sensitive text must not be persisted');
    await evaluate('location.reload()');
    await wait("document.querySelector('.plan-box')");
    assert.equal(await evaluate("document.querySelector('#request').value"), '');
    await fill('#request','1~4번 깃 설치해 줘');
    await click('보내기'); await wait("document.querySelector('.plan-box')");
  }
  if (liveAI) {
    await click('질문·수정하기'); await fill('#request','학생 계정으로 쓸 수 있다는 뜻이야? 일단 설명부터 해 줘'); await click('보내기');
    await wait(`!document.querySelector('.plan-box') && !document.querySelector('.pending-answer')`);
    assert.equal(await evaluate(`(async()=> (await (await window.fetch('/api/conversations/'+localStorage.getItem('installone-conversation'))).json()).status)()`),'answer');
    await fill('#request','알겠어. 아까 말한 네 대에 깃 준비해줘'); await click('보내기');
    await wait(`document.querySelector('.plan-box')`);
  }
  await shot('ui-light-plan');
  await click('4대로 설치 체험하기');
  await wait(`document.querySelectorAll('.result-card').length===4 && !document.querySelector('.result-card')?.innerText.includes('시작을 기다리고')`);
  await wait(`document.querySelector('.history-detail')?.innerText.includes('4 / 4대 처리됨')`);
  assert.ok(await evaluate("document.querySelector('.history-detail').innerText.includes('체험 결과 2대 성공')"));
  assert.deepEqual(await evaluate("[...document.querySelectorAll('.result-card .status')].map(el=>el.textContent)"), ['모의 신규 설치','모의 재사용','연결 실패','검증 실패']);
  assert.ok(await evaluate("document.querySelector('.history-outcome.attention')?.textContent.includes('일부 실패')"));
  assert.match(await evaluate(`document.body.innerText`),/모의 신규 설치/);
  await shot('ui-light-results');
  const savedConversationId = await evaluate("localStorage.getItem('installone-conversation')");
  assert.ok(savedConversationId, 'Starting installation must retain its conversation');
  assert.ok(await evaluate("document.querySelector('.saved-chat .bubble.user')?.textContent.includes('깃')"));
  const jobsBeforeResume = (await (await fetch(accessUrl+'api/jobs',{headers:apiHeaders})).json()).length;
  await evaluate('location.reload()');
  await wait("document.querySelectorAll('.result-card').length===4 && document.querySelector('.saved-chat .bubble.user')");
  await click('직접 질문하기');
  await wait("document.querySelector('.job-context') && document.querySelector('#request')");
  assert.ok(await evaluate("document.querySelector('.job-context').textContent.includes('이 작업에 저장된 결과') && document.querySelector('.job-context').textContent.includes('PC를 실시간 점검하거나 설정을 바꾸지는 않습니다')"));
  assert.equal(await evaluate("localStorage.getItem('installone-conversation')"), savedConversationId);
  await click('작업 결과 보기');
  await wait("document.querySelectorAll('.result-card').length===4 && scrollY===0");
  await click('직접 질문하기'); await wait("document.querySelector('.job-context')");
  if (!liveAI) {
    const replies = [];
    for (const question of ['결과·원인 설명', '다음 조치 안내', '비슷한 오류 비교', 'FAQ 초안 만들기']) {
      const before = await evaluate("[...document.querySelectorAll('.conversation .bubble.assistant p')].at(-1)?.textContent");
      await click(question);
      await wait(`[...document.querySelectorAll('.conversation .bubble.assistant p')].at(-1)?.textContent!==${JSON.stringify(before)} && !document.querySelector('.pending-answer')`);
      replies.push(await evaluate("[...document.querySelectorAll('.conversation .bubble.assistant p')].at(-1)?.textContent"));
    }
    assert.equal(new Set(replies).size, 4, 'Support buttons must answer different questions');
    assert.match(replies[1], /지금 할 일 한 가지/);
    assert.match(replies[2], /비교할 이전 작업 기록이 없습니다/);
    for (const section of ['증상:', '확인된 근거:', '가능한 원인:', '확인 순서:', '해결 확인 기준:']) assert.ok(replies[3].includes(section));
    await shot('ui-demo-faq');
    await fill('#request', '눌렀어'); await click('보내기');
    await wait("!document.querySelector('.pending-answer') && [...document.querySelectorAll('.conversation .bubble.assistant p')].at(-1)?.textContent.includes('어떤 상태나 오류')");
    assert.equal(await evaluate("Boolean(document.querySelector('.plan-box'))"), false, 'Acknowledgement must not revive an installation plan');
    await fill('#request', '확인 후 이어서 보낼 질문');
    await click('4번 설치 상태 다시 확인');
    await wait("!document.querySelector('.pending-answer') && !document.querySelector('#request').disabled && [...document.querySelectorAll('.conversation .bubble.assistant p')].at(-1)?.textContent.includes('4번은 이미 재확인했고')");
    assert.equal(await evaluate("document.querySelector('#request').value"), '확인 후 이어서 보낼 질문', 'Checking must preserve the unsent draft');
    assert.equal(await evaluate("localStorage.getItem('installone-conversation')"), savedConversationId);
    assert.equal(await evaluate("Boolean(document.querySelector('.history-detail'))"), false, 'Checking must stay in the chat');
    await click('다음 조치 안내');
    await wait("!document.querySelector('.pending-answer') && [...document.querySelectorAll('.conversation .bubble.assistant p')].at(-1)?.textContent.includes('지금 할 일 한 가지')");
    assert.match(await evaluate("[...document.querySelectorAll('.conversation .bubble.assistant p')].at(-1).textContent"), /3번의 ‘다시 확인’/);
    await click('3번 연결 다시 확인');
    await wait("!document.querySelector('.pending-answer') && [...document.querySelectorAll('.conversation .bubble.assistant p')].at(-1)?.textContent.includes('연결 확인도 실패')");
    const checkedReply = await evaluate("[...document.querySelectorAll('.conversation .bubble.assistant p')].at(-1).textContent");
    assert.match(checkedReply, /고정 실패 예시/);
    assert.match(checkedReply, /4번 PC의 새 설치 계획/);
    assert.doesNotMatch(checkedReply, /3번의 ‘다시 확인’/);
    assert.equal(await evaluate("localStorage.getItem('installone-conversation')"), savedConversationId);
    assert.equal(await evaluate("Boolean(document.querySelector('.plan-box'))"), false);
    await shot('ui-demo-rechecked-advice');
  }
  await fill('#request', '다른 일을 마치고 이어서 확인할 질문');
  await click('PC 연결'); await click('프로그램 설치');
  await wait("document.querySelector('#request')?.value==='다른 일을 마치고 이어서 확인할 질문'");
  await evaluate('location.reload()');
  await wait("document.querySelector('#request')?.value==='' && document.querySelector('.job-context')");
  assert.equal(await evaluate("Object.keys(localStorage).some(key=>key.startsWith('installone-draft:'))"), false, 'Drafts survive navigation only in memory, not reload or logout');
  assert.equal((await (await fetch(accessUrl+'api/jobs',{headers:apiHeaders})).json()).length, jobsBeforeResume, 'Returning must not reinstall');
  await shot('ui-chat-resumed');
  await click('작업 내역'); await wait("document.querySelector('.saved-chat')");
  await evaluate("document.querySelectorAll('.history-switch button')[1].click()");
  await wait(`Array.from(document.querySelectorAll('.job-list button strong')).some(el=>el.textContent===${JSON.stringify(discarded.messages[0].content)})`);
  await evaluate(`Array.from(document.querySelectorAll('.job-list button')).find(b=>b.querySelector('strong')?.textContent===${JSON.stringify(discarded.messages[0].content)}).click()`);
  await wait("!document.querySelector('.result-card') && document.querySelector('.conversation .bubble.user')");
  await click('이어서 대화하기');
  await wait(`localStorage.getItem('installone-conversation')===${JSON.stringify(discarded.conversation_id)} && document.querySelector('#request')`);
  assert.equal(await evaluate("Boolean(document.querySelector('.plan-box'))"), false, 'Resuming a discarded plan must not revive it');
  await click('작업 내역');
  await evaluate("document.querySelectorAll('.history-switch button')[0].click()");
  await evaluate("document.querySelector('.job-list button').click()");
  await wait("document.querySelectorAll('.result-card').length===4");
  if (!liveAI) {
    await evaluate(`(()=>{window.feedbackFetch=window.fetch;window.feedbackRequests=0;
      window.fetch=async(...args)=>{if(new URL(args[0],location.origin).pathname==='/api/conversations/turn'&&args[1]?.method==='POST'){
        window.feedbackRequests++;await new Promise(resolve=>window.releaseFeedback=resolve);
        const response=await window.feedbackFetch(...args);
        if(window.feedbackLong){const data=await response.json();data.question='FAQ 초안\\n\\n'+'확인된 근거: 저장된 기록을 바탕으로 확인하며 현재 상태를 단정하지 않습니다.\\n'.repeat(45)+'해결 확인 기준: 필요한 확인을 마쳤습니다.';data.messages.at(-1).content=data.question;
          return new Response(JSON.stringify(data),{headers:{'Content-Type':'application/json'}});}
        return response;
      }return window.feedbackFetch(...args);};})()`);
    await click('AI와 해결 방법 확인');
    await wait("document.querySelector('.turn-feedback.pending') && document.querySelector('.pending-answer')");
    assert.ok(await evaluate("[...document.querySelectorAll('.conversation .bubble.user p')].at(-1).textContent.includes('이 작업의 결과와 실패 원인을 분석해 줘')"));
    assert.equal(await evaluate("document.querySelector('#request').disabled"),true);
    await click('PC 연결'); await click('프로그램 설치');
    await wait("document.querySelector('.turn-feedback.pending') && document.querySelector('.pending-answer')");
    await evaluate("window.releaseFeedback()");
    await wait("document.querySelector('#request') && document.querySelector('[aria-label=\"작업 상담 질문\"]') && !document.querySelector('.pending-answer')");
    await wait("[...document.querySelectorAll('.conversation .bubble.assistant p')].at(-1)?.textContent.includes('체험 기록 기준의 안내')");
    await wait("document.activeElement===document.querySelector('.bubble.new-answer')");
    assert.equal(await evaluate("[...document.querySelectorAll('button')].some(b=>b.textContent.includes('답변 보기'))"),false);
    await evaluate("window.feedbackLong=true");
    const faqQuestionsBefore = await evaluate("[...document.querySelectorAll('.bubble.user p')].filter(p=>p.textContent.includes('다른 조교가 참고할 FAQ 초안')).length");
    await click('FAQ 초안 만들기');
    await wait("document.querySelector('.active-request .spinner') && document.querySelector('.pending-answer')");
    assert.ok(await evaluate("document.querySelector('.active-request').textContent.includes('FAQ 초안 만들기') && document.querySelector('.active-request').disabled"));
    assert.equal(await evaluate("[...document.querySelectorAll('.bubble.user p')].filter(p=>p.textContent.includes('다른 조교가 참고할 FAQ 초안')).length"),faqQuestionsBefore+1);
    await evaluate("document.querySelector('.active-request').click()");
    assert.equal(await evaluate('window.feedbackRequests'),2,'Double click must not send another request');
    await fill('#request','처리 중 중복 요청');
    await evaluate(`document.querySelector('#request').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true}))`);
    assert.equal(await evaluate('window.feedbackRequests'),2,'Enter while waiting must not send another request');
    await evaluate("document.querySelector('.turn-feedback').scrollIntoView({block:'center'})");
    await shot('ui-chat-pending');
    await send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
    await wait("(()=>{const box=document.querySelector('.conversation').getBoundingClientRect(),reply=document.querySelector('.pending-answer').getBoundingClientRect();return reply.top>=box.top && reply.bottom<=box.bottom;})()");
    assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'),true,'Pending feedback mobile overflow');
    await shot('ui-chat-pending-mobile');
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:1050,deviceScaleFactor:1,mobile:false});
    await evaluate("window.releaseFeedback()");
    await wait("document.querySelector('.conversation')?.textContent.includes('다른 조교가 참고할 FAQ 초안') && !document.querySelector('.pending-answer')");
    assert.equal(await evaluate("document.querySelector('.pending-answer')===null && !!document.querySelector('.bubble.new-answer')"),true);
    await wait("document.activeElement===document.querySelector('.bubble.new-answer')");
    assert.equal(await evaluate("(()=>{const box=document.querySelector('.conversation'),reply=box.querySelector('.bubble.new-answer');return Math.abs(reply.getBoundingClientRect().top-box.getBoundingClientRect().top)<3;})()"),true,'Long answer must open at its start');
    await shot('ui-chat-complete');
    const answerPosition = await evaluate("(()=>{const reply=document.querySelector('.bubble.new-answer'),r=reply.getBoundingClientRect();return {top:r.top,height:innerHeight,focused:document.activeElement===reply};})()");
    assert.ok(answerPosition.top >= -1 && answerPosition.top < answerPosition.height && answerPosition.focused, 'Long answer starts in the viewport without an extra button: '+JSON.stringify(answerPosition));
    await evaluate("window.fetch=async(...args)=>{if(new URL(args[0],location.origin).pathname==='/api/conversations/turn')throw new Error('검사용 연결 오류');return window.feedbackFetch(...args);}");
    await fill('#request','응답을 못 받아도 남아 있어야 하는 질문'); await click('보내기');
    await wait("document.querySelector('.turn-feedback.error') && !document.querySelector('.pending-answer')");
    assert.equal(await evaluate("document.querySelector('[role=alertdialog]')?.matches(':modal') && document.querySelector('[role=alertdialog]').contains(document.activeElement)"),true,'Errors must interrupt visibly and receive keyboard focus');
    await shot('ui-error-dialog');
    await send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
    assert.equal(await evaluate("(()=>{const r=document.querySelector('[role=alertdialog]').getBoundingClientRect();return r.top>=0&&r.left>=0&&r.bottom<=innerHeight&&r.right<=innerWidth;})()"),true,'Error dialog fits the mobile viewport');
    await shot('ui-error-dialog-mobile');
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:1050,deviceScaleFactor:1,mobile:false});
    assert.equal(await evaluate("document.querySelector('#request').value"),'응답을 못 받아도 남아 있어야 하는 질문');
    assert.equal(await evaluate("document.querySelector('.turn-feedback.complete')===null"),true);
    await evaluate("window.fetch=window.feedbackFetch");
    await click('작업 내역에서 결과 확인');
    await wait("document.querySelectorAll('.result-card').length===4 && scrollY===0 && !document.querySelector('[role=alertdialog]')");
    await click('직접 질문하기'); await wait("document.querySelector('#request')");
    await fill('#request','');
    assert.equal((await (await fetch(accessUrl+'api/jobs',{headers:apiHeaders})).json()).length, jobsBeforeResume, 'Support questions must not execute installations');
    await evaluate('location.reload()');
    await wait("document.querySelector('.conversation')?.textContent.includes('다른 조교가 참고할 FAQ 초안')");
    await shot('ui-light-support');
    await click('작업 내역');
    await wait("document.querySelectorAll('.result-card').length===4");
  }
  if (catalog.server.executor === 'mock') {
    await click('직접 질문하기'); await wait(`document.querySelector('.job-context')`);
    await fill('#request','이제 학생들이 바로 쓸 수 있어? 새로 설치하라는 뜻은 아니야'); await click('보내기');
    await wait(`document.querySelector('.bubble.assistant') && !document.querySelector('.pending-answer')`);
    const reply=await evaluate(`(async()=> (await (await window.fetch('/api/conversations/'+localStorage.getItem('installone-conversation'))).json()))()`);
    assert.equal(reply.status,'answer'); assert.ok(reply.job_id); assert.equal(reply.plan_id,undefined);
    if (liveAI) assert.match(reply.question,/모의|체험/);
    await shot('ui-light-help');
    await evaluate(`document.querySelector('button[aria-label="새 요청"]').click()`);
  }
  await click('PC 연결'); await wait(`document.body.innerText.includes('전체 연결 확인')`);
  const historyRequests = await evaluate(`performance.getEntriesByType('resource').filter(e=>new URL(e.name).pathname==='/api/jobs').length`);
  await click('전체 연결 확인');
  await wait(`document.body.innerText.includes('연결 확인 3대 · 확인 필요: 3번 PC') && [...document.querySelectorAll('button')].some(b=>b.textContent.includes('전체 연결 확인')&&!b.disabled)`);
  assert.equal(await evaluate(`performance.getEntriesByType('resource').filter(e=>new URL(e.name).pathname==='/api/jobs').length`),historyRequests,'Readiness must not reload job history');
  await click('연결 준비하기'); await shot('ui-light-connection');
  await click('프로그램 설치'); await wait(`document.querySelector('#request')`);
  await send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
  await wait(`innerWidth===390`);
  assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'),true,'Mobile overflow');
  assert.equal(await evaluate("[...document.querySelectorAll('.seat-row')].every(row=>{const boxes=[...row.children].map(e=>e.getBoundingClientRect());return boxes.every((box,i)=>i===0||box.left>=boxes[i-1].right-.5);})"),true,'Seat labels must not overlap');
  await shot('ui-light-mobile');
  const regression = {};
  if (!liveAI) regression.demo_support = { distinct_answers:4, faq_sections:5, completed_recheck_respected:true, acknowledgement_keeps_chat:true, checks_keep_conversation_and_draft:true, connection_check_changes_advice:true, no_new_installation:true };
  if (!liveAI) regression.chat_feedback = { immediate_question:true, action_spinner:true, navigation_retains_pending:true, duplicate_click_blocked:true, completion_notice:true, long_answer_start:true, failed_request_preserves_draft:true, mobile_width:390 };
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
    const before = (await (await fetch(accessUrl+'api/jobs?summary=true',{headers:apiHeaders})).json()).length;
    await evaluate("window.auditOriginalFetch=window.fetch;window.auditDrop=true;window.fetch=async(...args)=>{const response=await window.auditOriginalFetch(...args);if(window.auditDrop&&new URL(args[0],location.origin).pathname==='/api/jobs'&&args[1]?.method==='POST'){window.auditDrop=false;throw new TypeError('audit response lost');}return response;}");
    await click('1대로 설치 체험하기'); await wait("document.querySelector('[role=alertdialog]')?.innerText.includes('audit response lost')");
    await click('확인');
    await click('1대로 설치 체험하기'); await wait("document.querySelectorAll('.result-card').length===1 && document.body.innerText.includes('체험 결과 1대 성공')");
    await evaluate("window.fetch=window.auditOriginalFetch");
    const after = (await (await fetch(accessUrl+'api/jobs?summary=true',{headers:apiHeaders})).json()).length;
    assert.equal(after,before+1,'Recovery must not create a second installation');
    regression.lost_response_recovered = true;
    const response = await fetch(accessUrl+'api/labs',{method:'POST',headers:{...apiHeaders,'X-InstallONE-Token':catalog.token,'Content-Type':'application/json'},body:JSON.stringify({name:'<img src=x onerror=window.auditXss=1>'})});
    assert.equal(response.status,200);
    await evaluate("document.querySelector('button[aria-label=\"새로고침\"]').click()");
    await wait("document.querySelector('#lab').textContent.includes('<img')");
    assert.equal(await evaluate("window.auditXss===undefined && !document.querySelector('#lab img')"),true);
    regression.xss_escaped = true;
    await evaluate(`(async()=>{window.auditHistoryFetch=window.fetch;const latest=(await (await window.fetch('/api/jobs')).json())[0];window.auditHistoryBase=await (await window.fetch('/api/jobs/'+latest.id)).json();
      window.fetch=async(...args)=>{const u=new URL(args[0],location.origin);if(window.auditHistoryFixture&&u.pathname.startsWith('/api/jobs'))return new Response(JSON.stringify(u.pathname==='/api/jobs'?[window.auditHistoryFixture]:window.auditHistoryFixture),{headers:{'Content-Type':'application/json'}});return window.auditHistoryFetch(...args);};})()`);
    for (const [status, success, verified, message] of [
      ['needs_review',0,false,'설치기가 재부팅 필요를 보고했습니다. 자동 재부팅하지 않습니다.'],
      ['verification_failed',0,false,'설치 범위 미확인. 관리자 점검이 필요합니다.'],
      ['reused',1,true,'기존 설치 재사용. 요청한 설치 범위 확인.'],
    ]) {
      await evaluate(`(()=>{
        const j=structuredClone(window.auditHistoryBase);
        j.id='ui-safety-${status}';j.mode='ssh';j.state=${JSON.stringify(status==='needs_review'?'needs_review':'finished')};
        j.summary={total:1,completed:1,real_success:${success},mock_success:0,needs_review:${status === 'needs_review' ? 1 : 0}};
        j.plan.profile=${JSON.stringify(catalog.profiles.find(p=>p.engine==='winget'))};
        j.results=[{...j.results[0],status:${JSON.stringify(status)},detail:{scope_verified:${verified},message:${JSON.stringify(message)}}}];
        j.events=${status === 'needs_review' ? "[{device_id:j.results[0].device_id,stage:'reconcile',created:'2026-12-05T23:42:48Z',message:'설치 상태만 재조회합니다.'}]" : '[]'};window.auditHistoryFixture=j;
      })()`);
      await click('작업 내역');
      await evaluate(`document.querySelector('button[aria-label="새로고침"]').click()`);
      await wait(`document.querySelector('.job-list button')`);
      await evaluate(`document.querySelector('.job-list button').click()`);
      await wait(`document.querySelector('.result-card .status')?.classList.contains(${JSON.stringify(status)})`);
      assert.ok(await evaluate(`document.body.innerText.includes('${success}대 설치 확인')`));
      assert.ok(await evaluate(`document.querySelector('.result-card').textContent.includes(${JSON.stringify(message)})`));
      assert.equal(await evaluate(`document.querySelector('.result-card').textContent.includes('설치 식별자·버전 확인')`),verified);
      assert.equal(await evaluate("Boolean(document.querySelector('.history-help .primary-button'))"), !success, 'Failed and uncertain results need a visible next step');
      assert.equal(await evaluate("[...document.querySelectorAll('.result-card button')].some(b=>b.textContent==='설치 상태 다시 확인')"), ['needs_review', 'verification_failed'].includes(status), 'Offer read-only status checks for uncertain and failed verification');
      await shot('ui-safety-'+status);
      if(status==='needs_review') {
        assert.ok(await evaluate("document.querySelector('.blocked-install').textContent.includes('재확인했지만')"));
        assert.equal(await evaluate("document.querySelector('.blocked-install').textContent.includes('아래 버튼으로 먼저')"),false);
        assert.ok(await evaluate("document.querySelector('.result-card').textContent.includes('최근 재확인 요청:')"));
      }
    }
    await evaluate(`(()=>{
      const j=structuredClone(window.auditHistoryFixture);j.id='ui-reviewed-msi';j.summary.real_success=0;
      j.results[0].status='not_installed';j.results[0].detail={message:'Eclipse 설치 없음',components:[
        {name:'Eclipse Temurin JDK 21',package_id:'EclipseAdoptium.Temurin.21.JDK',status:'verified_after_review',version:'21.0.13.10002',expected_version:'21.0.13.102',version_mapping_verified:true},
        {name:'Eclipse',package_id:'EclipseFoundation.Eclipse.Java',status:'not_installed'}]};
      window.auditHistoryFixture=j;
    })()`);
    await evaluate('document.querySelector(\'button[aria-label="새로고침"]\').click()');
    await wait("document.querySelector('.job-list button')");
    await evaluate("document.querySelector('.job-list button').click()");
    await wait("document.querySelector('.result-card .status')?.classList.contains('not_installed')");
    await evaluate("document.querySelector('.result-card details').open=true");
    const mappedResult = await evaluate("document.querySelector('.result-card').innerText");
    assert.match(mappedResult,/21\.0\.13\.10002/);assert.match(mappedResult,/요청 버전 21\.0\.13\.102과의 대응 확인/);
    assert.match(mappedResult,/공식 MSI 정보·제품 코드·설치 범위/);
    assert.ok(await evaluate("document.body.innerText.includes('0대 설치 확인')"), 'JDK alone cannot complete Eclipse');
    await shot('ui-reviewed-msi');
    await evaluate('window.fetch=window.auditHistoryFetch');
    regression.safety_status_rendering = true;
    // Presentation fixtures exercise a busy history without inserting synthetic jobs into storage.
    await evaluate(`(()=>{
      window.auditManyJobs=Array.from({length:24},(_,i)=>{
        const j=structuredClone(window.auditHistoryBase), kind=i%4;
        j.id='history-fixture-'+i;j.mode='ssh';j.state=kind===3?'running':kind===2?'needs_review':'finished';
        j.created=new Date(Date.UTC(2026,10,29,12)-i*60000).toISOString();
        if(i===1)j.plan.profile.name='아주 긴 이름의 Python 데이터 분석과 인공지능 개발환경 실습 프로그램';
        j.summary={total:4,completed:kind===3?1:4,real_success:kind===0?4:kind===3?1:3,mock_success:0,needs_review:kind===2?1:0};
        j.results=Array.from({length:4},(_,seat)=>({...j.results[0],device_id:'fixture-'+seat,seat:seat+1,
          status:kind===3&&seat>0?'running':seat===3&&kind===1?'install_failed':seat===3&&kind===2?'needs_review':'installed',detail:{message:'화면 검사용 결과'}}));
        j.events=[];return j;
      });
      window.auditManyChats=Array.from({length:50},(_,i)=>({conversation_id:'history-chat-'+i,lab_id:window.auditHistoryBase.plan.lab_id,
        title:i===0?'1번부터 4번 PC에 Python 설치해줘. 실패한 좌석의 원인을 분석하고 다음에 할 일을 알려줘':'Python 설치 문의 '+(i+1),
        updated_at:new Date(Date.UTC(2026,10,29,13)-i*60000).toISOString(),message_count:9,job_id:i%2?'':window.auditManyJobs[0].id}));
      window.fetch=async(...args)=>{
        const u=new URL(args[0],location.origin);let data;
        if(u.pathname==='/api/jobs')data=window.auditManyJobs;
        else if(u.pathname.startsWith('/api/jobs/history-fixture-'))data=window.auditManyJobs.find(j=>j.id===u.pathname.split('/').at(-1));
        else if(u.pathname==='/api/conversations')data=window.auditManyChats;
        else if(u.pathname.startsWith('/api/conversations/history-chat-')){
          const c=window.auditManyChats.find(c=>c.conversation_id===u.pathname.split('/').at(-1));
          data={...c,status:'answer',messages:[{role:'user',content:c.title},{role:'assistant',content:'확인한 결과와 다음 조치를 설명합니다.'}]};
        }
        return data===undefined?window.auditHistoryFetch(...args):new Response(JSON.stringify(data),{headers:{'Content-Type':'application/json'}});
      };
    })()`);
    await evaluate("document.querySelector('button[aria-label=\"새로고침\"]').click()");
    await wait("document.querySelector('.history-list-count')?.textContent.includes('24개') && document.querySelector('.result-card')?.textContent.includes('화면 검사용')");
    assert.equal(await evaluate("document.querySelectorAll('.history-records button').length"),8);
    assert.equal(await evaluate("document.querySelectorAll('.saved-chat[open]').length"),0,'Results precede collapsed chats');
    assert.ok(await evaluate("!!(document.querySelector('.result-card').compareDocumentPosition(document.querySelector('.saved-chat')) & Node.DOCUMENT_POSITION_FOLLOWING)"));
    await shot('ui-history-many-jobs');
    await evaluate("document.querySelector('[aria-label=\"다음 기록 페이지\"]').click()");
    await wait("document.querySelector('.history-pagination')?.textContent.includes('2 / 3')");
    await evaluate("document.querySelector('.history-records button').click()");
    await wait("localStorage.getItem('installone-history')==='history-fixture-8' && document.querySelector('.history-records [aria-current=true]')");
    await evaluate("(()=>{const s=document.querySelector('[aria-label=\"작업 상태 필터\"]');s.value='attention';s.dispatchEvent(new Event('change',{bubbles:true}));})()");
    await wait("document.querySelector('.history-list-count')?.textContent.includes('12개')");
    assert.ok(await evaluate("[...document.querySelectorAll('.history-records button')].every(b=>b.querySelector('.history-outcome.attention'))"));
    await fill('[aria-label="기록 검색"]','아주 긴 이름');
    await wait("document.querySelectorAll('.history-records button').length===1");
    await evaluate("document.querySelector('.history-records button').click()");
    await wait("document.querySelector('.history-detail h2')?.textContent.includes('아주 긴 이름')");
    assert.equal(await evaluate("document.querySelector('.history-detail .history-outcome').textContent"),'일부 실패');
    assert.ok(await evaluate("!!(document.querySelector('.history-help').compareDocumentPosition(document.querySelector('.result-card')) & Node.DOCUMENT_POSITION_FOLLOWING)"), 'Help appears before the long result list');
    for (const width of [1440, 768, 390, 320]) {
      await send('Emulation.setDeviceMetricsOverride',{width,height:1050,deviceScaleFactor:1,mobile:width<768});
      await evaluate("document.querySelector('.history-detail').scrollIntoView({block:'start'})");
      assert.ok(await evaluate('document.documentElement.scrollWidth<=innerWidth'), 'Failure guidance overflow at '+width);
      assert.ok(await evaluate("(()=>{const a=document.querySelector('.history-help .primary-button').getBoundingClientRect(),b=document.querySelector('.history-help .text-button').getBoundingClientRect();return a.right<=b.left||a.bottom<=b.top})()"), 'Help actions must not overlap');
      await shot('ui-failure-guidance-'+width);
    }
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:1050,deviceScaleFactor:1,mobile:false});
    await evaluate(`(()=>{
      window.auditHelpFetch=window.fetch;window.auditHelpRequests=[];
      window.fetch=async(...args)=>{
        const u=new URL(args[0],location.origin);
        if(u.pathname==='/api/conversations/turn'){
          const request=JSON.parse(args[1].body);window.auditHelpRequests.push(request);
          return new Response(JSON.stringify({conversation_id:'history-help-chat',status:'answer',version:1,
            job_id:request.job_id,lab_id:request.lab_id,messages:[{role:'user',content:request.text},{role:'assistant',content:'화면 검사용 상담 응답'}]}),{headers:{'Content-Type':'application/json'}});
        }
        return window.auditHelpFetch(...args);
      };
    })()`);
    await click('AI와 해결 방법 확인');
    await wait("document.querySelector('.conversation')?.textContent.includes('화면 검사용 상담 응답')");
    const helpRequests = await evaluate('window.auditHelpRequests');
    assert.equal(helpRequests.length,1);
    assert.equal(helpRequests[0].job_id,'history-fixture-1', 'Discuss the selected failed job');
    assert.match(helpRequests[0].text,/확인된 사실과 추정/);
    assert.ok(await evaluate("document.querySelector('.job-context')?.textContent.includes('아주 긴 이름')"));
    await evaluate('window.fetch=window.auditHelpFetch');
    await click('작업 내역');
    await wait("document.querySelector('.history-help')");
    regression.failure_guidance = { failed:true, uncertain:true, partial_failure:true, success_unchanged:true, correct_job_context:true, widths:[1440,768,390,320] };
    await fill('[aria-label="기록 검색"]','존재하지 않는 검색어');
    await wait("document.querySelector('.history-no-results')");
    assert.equal(await evaluate("document.querySelectorAll('.history-records button').length"),0);
    await evaluate("document.querySelectorAll('.history-switch button')[1].click()");
    await wait("document.querySelector('.history-list-count')?.textContent.includes('50개') && document.querySelector('.history-detail h2')?.textContent.includes('1번부터')");
    assert.equal(await evaluate("document.querySelectorAll('.history-records button').length"),8);
    assert.equal(await evaluate("document.querySelector('[aria-label=\"작업 상태 필터\"]')"),null);
    await shot('ui-history-many-chats');
    for(let page=2;page<=7;page++){
      await evaluate("document.querySelector('[aria-label=\"다음 기록 페이지\"]').click()");
      await wait(`document.querySelector('.history-pagination')?.textContent.includes('${page} / 7')`);
    }
    assert.equal(await evaluate("document.querySelectorAll('.history-records button').length"),2);
    assert.ok(await evaluate("document.querySelector('[aria-label=\"다음 기록 페이지\"]').disabled"));
    await fill('[aria-label="기록 검색"]','문의 42');
    await wait("document.querySelectorAll('.history-records button').length===1");
    await evaluate("document.querySelector('.history-records button').click()");
    await wait("document.querySelector('.history-detail h2')?.textContent==='Python 설치 문의 42'");
    await fill('[aria-label="기록 검색"]','');
    for (const width of [1440, 1024, 768, 390, 320]) {
      await send('Emulation.setDeviceMetricsOverride',{width,height:1050,deviceScaleFactor:1,mobile:width<768});
      await evaluate('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))');
      assert.ok(await evaluate('document.documentElement.scrollWidth<=innerWidth'), 'History overflow at '+width);
      assert.ok(await evaluate("(()=>{const a=document.querySelector('.history-sidebar').getBoundingClientRect(),b=document.querySelector('.history-detail').getBoundingClientRect();return a.right<=b.left||a.bottom<=b.top})()"),'History panels must not overlap');
      await shot('ui-history-width-'+width);
    }
    const historyAX=await send('Accessibility.getFullAXTree');
    assert.deepEqual(historyAX.nodes.filter(n=>!n.ignored&&['button','textbox','searchbox','combobox'].includes(n.role?.value)&&!n.name?.value),[]);
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:1050,deviceScaleFactor:1,mobile:false});
    await evaluate("window.fetch=window.auditHistoryFetch;document.querySelectorAll('.history-switch button')[0].click();document.querySelector('button[aria-label=\"새로고침\"]').click()");
    await wait("document.querySelectorAll('.history-records button').length<8 && !document.querySelector('.history-pagination')");
    regression.busy_history = { jobs:24, chats:50, page_size:8, filters:true, search:true, partial_failure:true, collapsed_chats:true, widths:[1440,1024,768,390,320] };
    assert.equal(await evaluate("document.querySelectorAll('nav button').length"),5,'Monitoring joins navigation; lab management stays inside the workspace');
    await click('PC 연결'); await wait("document.querySelector('input[placeholder=\"예: 공학관 1224호\"]')");
    await fill('input[placeholder="예: 공학관 1224호"]', '공학관 1224호 UI 검사');
    await click('실습실 추가'); await wait("document.querySelector('#manual-connection') && document.body.innerText.includes('공학관 1224호 UI 검사')");
    const createdLab = await evaluate("document.querySelector('#lab').value");
    await click('프로그램 관리'); await wait(`document.querySelector('#program-guide')`);
    await click('안내 접기');
    assert.match(await evaluate('document.body.innerText'), /선택한 실습실에 등록된 PC가 없어요/);
    assert.equal(await evaluate(`[...document.querySelectorAll('button')].find(b=>b.textContent==='검색').disabled`), true);
    await click('PC 연결로 이동');
    await wait(`document.querySelector('#manual-connection') && document.querySelector('#lab').value===${JSON.stringify(createdLab)}`);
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
    assert.ok((await (await fetch(accessUrl+'api/catalog',{headers:apiHeaders})).json()).labs.some(l=>l.id===createdLab), 'Cancel keeps lab');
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
    const remaining = (await (await fetch(accessUrl+'api/catalog',{headers:apiHeaders})).json()).labs.length;
    await evaluate('window.confirm=()=>true');
    for (let count=remaining; count>0; count--) {
      await wait("document.querySelector('article.panel .danger:not(:disabled)')");
      await evaluate("document.querySelector('article.panel .danger').click()");
      await wait(`document.querySelectorAll('article.panel').length===${count-1}`);
    }
    await evaluate('window.confirm=window.auditConfirm');
    assert.equal((await (await fetch(accessUrl+'api/catalog',{headers:apiHeaders})).json()).labs.length,0);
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
    const recreated = (await (await fetch(accessUrl+'api/catalog',{headers:apiHeaders})).json()).labs;
    assert.equal(recreated.length,1,'Create exactly one lab');
    assert.equal(await evaluate("document.querySelector('#lab').value"),recreated[0].id,'New lab selected for PC registration');
    await click('프로그램 설치'); await wait("document.querySelector('#request')");
    regression.empty_labs_recovery = true;
  }
  assert.equal(await evaluate("document.cookie.includes('installone_session')"), false, 'Session must be HttpOnly');
  if (process.env.INSTALLONE_UI_SETUP) {
    await click('계정'); await wait(`document.querySelector('.operator-dialog').open`);
    assert.ok(await evaluate('document.documentElement.scrollWidth<=innerWidth'), 'Account dialog mobile overflow');
    await shot('ui-password-change');
    await fill('#current-password', password);
    await fill('#new-password', password + '-new');
    await fill('#new-password-confirm', password + '-new');
    await click('비밀번호 변경');
    await wait(`!!document.querySelector('#operator-password')`);
    assert.equal((await fetch(accessUrl+'api/catalog', {headers:apiHeaders})).status,401, 'Password change revokes other browser sessions');
    await fill('#operator-password', password + '-new'); await click('로그인');
    await wait(`!!document.querySelector('#request')`);
    await evaluate('location.reload()');
    await wait(`!!document.querySelector('#request')`);
  }
  await click('로그아웃'); await wait("document.querySelector('#operator-password')");
  assert.equal(await evaluate("!!document.querySelector('#request')"), false, 'Logout clears management UI');
  assert.equal(await evaluate("Object.keys(localStorage).some(key=>key.startsWith('installone-'))"), false, 'Logout clears local navigation and old drafts');
  await shot('ui-operator-logout');
  regression.operator_auth = { anonymous_api_denied:true, login:true, http_only:true, logout:true, local_data_cleared:true };
  regression.runtime_errors = errors;
  await fs.writeFile(path.join(outputDir,'ui-regression.json'),JSON.stringify(regression,null,2));
  assert.deepEqual(errors,[]);
});
console.log(`UI smoke OK (${liveAI ? 'real HaiGPT, free-form clarification, mid-plan explanation, job discussion' : 'mock AI'}): catalog search/register, request queue, 4-PC Git mock install, bulk readiness, mobile 390px, no runtime errors; owned target closed.`);
