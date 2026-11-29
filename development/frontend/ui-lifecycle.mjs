import { randomUUID } from 'node:crypto';

// This borrows a debugger endpoint. It owns only the target it creates, not the browser.
export async function withPage(endpoint, url, run, { timeoutMs = 10000, fetchImpl = fetch, WebSocketImpl = WebSocket } = {}) {
  const marker = 'about:blank#installone-ui-' + randomUUID();
  let target, ws, nextId = 0, connectionError, primaryError, result;
  const pending = new Map(), errors = [], cleanupErrors = [];
  async function limited(operation, label, cancel = () => {}) {
    let timer;
    try {
      return await Promise.race([operation, new Promise((_, reject) => {
        timer = setTimeout(() => { cancel(); reject(new Error(label + ' timed out')); }, timeoutMs);
      })]);
    } finally { clearTimeout(timer); }
  }
  async function http(path, method = 'GET', json = true) {
    const controller = new AbortController();
    return limited((async () => {
      const response = await fetchImpl(endpoint + path, { method, signal: controller.signal });
      if (!response.ok) throw new Error('Debugger HTTP ' + response.status);
      return json ? response.json() : response.text();
    })(), 'Debugger HTTP', () => controller.abort());
  }
  function disconnected(event) {
    connectionError = new Error('CDP connection ' + event.type);
    for (const request of pending.values()) request.reject(connectionError);
    pending.clear();
  }
  function message(event) {
    let value;
    try { value = JSON.parse(event.data); } catch { disconnected({ type: 'invalid response' }); return; }
    if (value.id) {
      const request = pending.get(value.id);
      if (!request) return;
      pending.delete(value.id);
      if (value.error) request.reject(new Error(value.error.message || 'CDP command failed'));
      else request.resolve(value.result);
    } else if (value.method === 'Runtime.exceptionThrown') errors.push(value.params.exceptionDetails.text);
  }
  async function send(method, params = {}) {
    if (connectionError) throw connectionError;
    if (!ws || ws.readyState !== 1) throw new Error('CDP socket is not open');
    const id = ++nextId;
    try {
      return await limited(new Promise((resolve, reject) => {
        pending.set(id, { resolve, reject });
        ws.send(JSON.stringify({ id, method, params }));
      }), 'CDP ' + method);
    } finally { pending.delete(id); }
  }
  try {
    // A unique blank URL lets cleanup recover ownership if creation succeeds but its response is lost.
    target = await http('/json/new?' + encodeURIComponent(marker), 'PUT');
    if (!target?.id || !target.webSocketDebuggerUrl) throw new Error('Invalid debugger target');
    ws = new WebSocketImpl(target.webSocketDebuggerUrl);
    ws.addEventListener('error', disconnected);
    ws.addEventListener('close', disconnected);
    ws.addEventListener('message', message);
    let opened, failed;
    try {
      await limited(new Promise((resolve, reject) => {
        opened = resolve;
        failed = () => reject(new Error('CDP connection failed'));
        ws.addEventListener('open', opened);
        ws.addEventListener('error', failed);
        ws.addEventListener('close', failed);
      }), 'CDP connection');
    } finally {
      ws.removeEventListener('open', opened);
      ws.removeEventListener('error', failed);
      ws.removeEventListener('close', failed);
    }
    await send('Page.navigate', { url });
    result = await run({ send, errors });
  } catch (error) { primaryError = error; }
  finally {
    if (ws?.readyState === 1 && !connectionError) {
      try { await send('Page.close'); } catch { /* The independent HTTP close below verifies cleanup. */ }
    }
    try {
      if (!target?.id) target = (await http('/json/list')).find(item => item.url === marker);
      if (target?.id) {
        try { await http('/json/close/' + encodeURIComponent(target.id), 'GET', false); }
        catch { /* A successful Page.close can already have removed the target. */ }
        if ((await http('/json/list')).some(item => item.id === target.id)) cleanupErrors.push(new Error('Owned browser target remains open'));
      }
    } catch (error) { cleanupErrors.push(error); }
    finally {
      if (ws) {
        let closed;
        try {
          if (ws.readyState !== 3) await limited(new Promise((resolve, reject) => {
            closed = resolve;
            ws.addEventListener('close', closed);
            try { ws.close(); } catch (error) { reject(error); }
          }), 'CDP socket close');
        } catch (error) { cleanupErrors.push(error); }
        finally {
          if (closed) ws.removeEventListener('close', closed);
          disconnected({ type: 'disposed' });
          ws.removeEventListener('message', message);
          ws.removeEventListener('error', disconnected);
          ws.removeEventListener('close', disconnected);
        }
      }
    }
  }
  if (cleanupErrors.length) throw new AggregateError([...(primaryError ? [primaryError] : []), ...cleanupErrors], 'UI test cleanup failed');
  if (primaryError) throw primaryError;
  return result;
}
