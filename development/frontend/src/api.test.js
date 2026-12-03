import assert from 'node:assert/strict';
import test from 'node:test';
import { parseDeviceCsv, parseDeviceFiles, historyOutcome, restoreConversation, registeredTargets, checkConnections, resultSummary } from './api.js';

const device = { seat: 1, host: '192.168.50.18', device_uuid: '12345678-1234-1234-1234-123456789abc',
  user: 'labadmin', host_key: 'preserved', approved_test_vm: true };

test('PC cards show the current stage and keep technical logs out of the summary', () => {
  const running = { status: 'running', detail: { message: 'PATH C:\\internal 900 seconds', launch_ready: false } };
  assert.equal(resultSummary(running, 'install'), '프로그램을 설치하고 있어요.');
  assert.equal(resultSummary(running, 'verification'), '설치가 잘됐는지 확인하고 있어요.');
  assert.equal(resultSummary({ status: 'verification_failed', detail: { reason: 'launch_failed' } }), '프로그램을 설치했지만 실행 준비를 마치지 못했어요.');
  for (const status of ['queued', 'checking', 'installed', 'reused', 'connection_failed', 'install_failed', 'needs_review']) {
    assert.doesNotMatch(resultSummary({ ...running, status }), /PATH|internal|900/);
  }
});

test('registration checks only imported devices in the selected lab, excluding revoked keys', () => {
  const first = { ...device, id: 'one', lab_id: 'demo' };
  const revoked = { ...first, id: 'two', device_uuid: 'revoked' };
  const catalog = { devices: [first, revoked, { ...first, lab_id: 'other' }, { ...first, device_uuid: 'old' }] };
  assert.deepEqual(registeredTargets(catalog, 'demo', [{ ...device, device_uuid: device.device_uuid.toUpperCase() }, { ...revoked, revoked_key: 'key' }]), [first]);
});

test('first connection checks continue after failures and use at most four requests', async () => {
  const devices = Array.from({ length: 9 }, (_, i) => ({ id: i + 1, seat: i + 1 }));
  let active = 0, peak = 0;
  const progress = [], calls = [];
  const result = await checkConnections(devices, value => progress.push(value), async path => {
    calls.push(path); active++; peak = Math.max(peak, active);
    await new Promise(resolve => setTimeout(resolve, 1)); active--;
    if (path === '/devices/2/readiness') throw new Error('offline');
    return { status: path === '/devices/3/readiness' ? 'authentication_failed' : 'ready' };
  });
  assert.equal(peak, 4);
  assert.equal(new Set(calls).size, 9);
  assert.deepEqual({ ...result, failed: result.failed.sort() }, { total: 9, ready: 7, failed: [2, 3] });
  assert.equal(progress.at(-1).done, 9);
});

test('history distinguishes completion from partial failure, uncertainty and running work', () => {
  const job = { state: 'finished', mode: 'ssh', summary: { total: 4, completed: 4, real_success: 3, mock_success: 0, needs_review: 0 } };
  assert.deepEqual(historyOutcome(job), { group: 'attention', title: '일부 실패', success: 3, review: 0, failed: 1 });
  assert.equal(historyOutcome({ ...job, summary: { ...job.summary, real_success: 0 } }).title, '실패');
  assert.deepEqual(historyOutcome({ ...job, summary: { ...job.summary, needs_review: 1 } }),
    { group: 'attention', title: '확인 필요', success: 3, review: 1, failed: 0 });
  assert.equal(historyOutcome({ ...job, state: 'running', summary: { ...job.summary, completed: 3 } }).group, 'running');
  assert.equal(historyOutcome({ ...job, summary: { ...job.summary, real_success: 4 } }).group, 'done');
  assert.deepEqual(historyOutcome({ ...job, mode: 'mock', summary: { ...job.summary, real_success: 0, mock_success: 4 } }),
    { group: 'done', title: '완료', success: 4, review: 0, failed: 0 });
});

test('PC imports accept BOM and files containing one object or an array without dropping fields', () => {
  assert.deepEqual(parseDeviceFiles(['\uFEFF' + JSON.stringify(device), JSON.stringify([device])]), [device, device]);
});
test('PC imports reject malformed preview data before rendering', () => {
  for (const value of [null, [null], 1, 'text', [], [[device]], { ...device, seat: '1' },
    { ...device, seat: 0 }, { ...device, seat: 10001 }, { ...device, host: {} }, { ...device, host: '' }]) {
    assert.throws(() => parseDeviceFiles([JSON.stringify(value)]));
  }
  assert.throws(() => parseDeviceFiles(['{']));
});
test('PC imports enforce the total number of records across files', () => {
  assert.equal(parseDeviceFiles([JSON.stringify(Array(200).fill(device))]).length, 200);
  assert.throws(() => parseDeviceFiles([JSON.stringify(Array(200).fill(device)), JSON.stringify(device)]));
  assert.throws(() => parseDeviceFiles([]));
});
test('CSV retains explicit approval and rejects invalid approval text', () => {
  assert.equal(parseDeviceCsv('1,uuid,192.168.50.18,22,lab,true')[0].approved_test_vm, true);
  assert.equal(parseDeviceCsv('1,uuid,192.168.50.18,22,lab,false')[0].approved_test_vm, false);
  assert.throws(() => parseDeviceCsv('1,uuid,192.168.50.18,22,lab,yes'));
});

test('CSRF token stays in memory; authentication uses the HttpOnly cookie', async () => {
  const originalFetch = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, options) => {
    calls.push([url, options]);
    return { ok: true, json: async () => url.endsWith('/catalog') ? { token: 'csrf-fixture' } : {} };
  };
  try {
    const { api } = await import('./api.js?direct-access-test');
    await api('/catalog');
    await api('/labs', { name: 'test' });
    assert.deepEqual(calls[0][1].headers, {});
    assert.equal(calls[1][1].headers['X-InstallONE-Token'], 'csrf-fixture');
    assert.ok(calls.every(([, options]) => !('X-InstallONE-Access' in options.headers)));
  } finally { globalThis.fetch = originalFetch; }
});

test('expired session notifies the login gate and drops the old CSRF token', async () => {
  const originalFetch = globalThis.fetch, originalWindow = globalThis.window;
  const events = [];
  globalThis.window = { dispatchEvent: event => events.push(event.type) };
  globalThis.fetch = async () => ({ ok:false, status:401, json:async()=>({detail:'로그인 필요'}) });
  try {
    const { api } = await import('./api.js?expired-test');
    await assert.rejects(api('/jobs'), /로그인 필요/);
    assert.deepEqual(events, ['installone-auth-required']);
    events.length = 0;
    await assert.rejects(api('/auth/login', {password:'wrong'}));
    assert.deepEqual(events, [], 'A failed password must stay on the login form');
  } finally { globalThis.fetch = originalFetch; globalThis.window = originalWindow; }
});

test('server restart refreshes CSRF once, never retries an ambiguous or denied request', async () => {
  const originalFetch = globalThis.fetch;
  const calls = [];
  const replies = [
    {ok:false,status:403,data:{code:'csrf_expired'}},
    {ok:true,status:200,data:{token:'new-csrf'}},
    {ok:true,status:200,data:{id:'one-job'}},
    {ok:false,status:403,data:{detail:'origin denied'}},
    {ok:false,status:500,data:{detail:'unknown result'}},
  ];
  globalThis.fetch = async (url, options) => {
    calls.push([url,options]);
    const next = replies.shift();
    return {...next, json:async()=>next.data};
  };
  try {
    const { api } = await import('./api.js?restart-test');
    assert.deepEqual(await api('/jobs', {plan_id:'test'}, {'X-Test':'preserved'}), {id:'one-job'});
    assert.equal(calls[2][1].headers['X-InstallONE-Token'], 'new-csrf');
    assert.equal(calls[2][1].headers['X-Test'], 'preserved');
    assert.equal(calls[2][1].body, calls[0][1].body);
    await assert.rejects(api('/jobs', {}), /origin denied/);
    await assert.rejects(api('/jobs', {}), /unknown result/);
    assert.equal(calls.length, 5);
  } finally { globalThis.fetch = originalFetch; }
});

test('startup restores existing conversations and drops only missing database pointers', async () => {
  const originalFetch = globalThis.fetch, originalStorage = globalThis.localStorage;
  const stored = new Map([['installone-conversation', 'previous-db-chat'], ['installone-lab', 'demo']]);
  globalThis.localStorage = { getItem: key => stored.get(key), removeItem: key => stored.delete(key) };
  const calls = [];
  const conversation = { conversation_id: 'previous-db-chat', lab_id: 'demo', messages: [{ content: 'saved chat' }] };
  let status = 200;
  globalThis.fetch = async (url, options) => {
    calls.push([url, options.method]);
    return { ok: status === 200, status, json: async () => status === 200 ? conversation : { detail: '요청한 항목이 없습니다.' } };
  };
  try {
    assert.deepEqual(await restoreConversation(), conversation);
    assert.equal(stored.get('installone-conversation'), conversation.conversation_id);
    status = 404; // Same origin, different mode/record file after restarting the server.
    assert.equal(await restoreConversation(), null);
    assert.equal(stored.has('installone-conversation'), false);
    assert.equal(stored.get('installone-lab'), 'demo');
    assert.equal(await restoreConversation(), null);
    assert.deepEqual(calls, Array(2).fill(['/api/conversations/previous-db-chat', 'GET']));
  } finally { globalThis.fetch = originalFetch; globalThis.localStorage = originalStorage; }
});

test('startup retains the conversation on auth, server and network failures', async () => {
  const originalFetch = globalThis.fetch, originalStorage = globalThis.localStorage, originalWindow = globalThis.window;
  const stored = new Map([['installone-conversation', 'saved-chat']]);
  globalThis.localStorage = { getItem: key => stored.get(key), removeItem: key => stored.delete(key) };
  globalThis.window = { dispatchEvent: () => {} };
  try {
    for (const status of [401, 403, 500]) {
      globalThis.fetch = async () => ({ ok: false, status, json: async () => ({ detail: 'real failure' }) });
      await assert.rejects(restoreConversation(), error => error.status === status && error.message === 'real failure');
      assert.equal(stored.get('installone-conversation'), 'saved-chat');
    }
    globalThis.fetch = async () => { throw new TypeError('network failure'); };
    await assert.rejects(restoreConversation(), /network failure/);
    assert.equal(stored.get('installone-conversation'), 'saved-chat');
  } finally { globalThis.fetch = originalFetch; globalThis.localStorage = originalStorage; globalThis.window = originalWindow; }
});

test('a delayed missing conversation response does not clear a newer conversation', async () => {
  const originalFetch = globalThis.fetch, originalStorage = globalThis.localStorage;
  const stored = new Map([['installone-conversation', 'old-chat']]);
  globalThis.localStorage = { getItem: key => stored.get(key), removeItem: key => stored.delete(key) };
  globalThis.fetch = async () => {
    stored.set('installone-conversation', 'new-chat');
    return { ok: false, status: 404, json: async () => ({ detail: 'not found' }) };
  };
  try {
    assert.equal(await restoreConversation(), null);
    assert.equal(stored.get('installone-conversation'), 'new-chat');
  } finally { globalThis.fetch = originalFetch; globalThis.localStorage = originalStorage; }
});
