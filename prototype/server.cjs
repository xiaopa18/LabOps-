const http = require('node:http');
const { createReadStream } = require('node:fs');
const { stat, realpath } = require('node:fs/promises');
const { extname, isAbsolute, relative, resolve } = require('node:path');
const { openWorkspace, seedWorkspace, WorkspaceError } = require('./workspace.cjs');

const typeByExtension = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.md': 'text/plain; charset=utf-8'
};

function sendJson(response, status, body) {
  response.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' });
  response.end(JSON.stringify(body));
}

async function requestJson(request) {
  if (request.headers['content-type']?.split(';')[0] !== 'application/json') throw new WorkspaceError(415, '请使用 JSON 请求。');
  const body = [];
  let size = 0;
  for await (const chunk of request) {
    size += chunk.length;
    if (size > 96 * 1024) throw new WorkspaceError(413, '请求内容超出大小限制。');
    body.push(chunk);
  }
  let value;
  try { value = JSON.parse(Buffer.concat(body).toString('utf8')); } catch { throw new WorkspaceError(400, '无法读取请求 JSON。'); }
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new WorkspaceError(400, '请求 JSON 需要一个对象。');
  return value;
}

async function startPreview({ root = resolve(__dirname, '..', 'exp_workspace'), port = Number(process.env.LABOPS_PORT || 4185), sample = true } = {}) {
  const staticRoot = await realpath(__dirname);
  if (sample) await seedWorkspace(root);
  const workspace = openWorkspace(root);
  let cached, pendingScan;
  function refresh() {
    if (pendingScan) return pendingScan;
    pendingScan = workspace.scan().then(snapshot => { cached = snapshot; return snapshot; }).finally(() => { pendingScan = null; });
    return pendingScan;
  }
  await refresh();

  async function api(request, response, url) {
    const { method } = request;
    const param = key => url.searchParams.get(key);
    switch (`${method} ${url.pathname}`) {
      case 'GET /api/workspace': return sendJson(response, 200, cached);
      case 'GET /api/workspace/draft':
        return sendJson(response, 200, await workspace.preview(param('algo'), 'drafts', param('folder'), param('revision')));
      case 'GET /api/workspace/version':
        return sendJson(response, 200, await workspace.preview(param('algo'), 'versions', param('version')));
      case 'GET /api/workspace/output': return sendJson(response, 200, await workspace.readOutput(param('path')));
      case 'POST /api/workspace/refresh':
        await requestJson(request);
        return sendJson(response, 200, await refresh());
      case 'POST /api/workspace/archive': {
        const result = await workspace.archive(await requestJson(request));
        if (pendingScan) await pendingScan.catch(() => {});
        await refresh().catch(error => console.error('Workspace scan:', error.message));
        return sendJson(response, 201, { result, workspace: cached });
      }
      default: throw new WorkspaceError(404, '找不到工作区接口。');
    }
  }

  const server = http.createServer(async (request, response) => {
    response.setHeader('Cache-Control', 'no-store');
    response.setHeader('X-Content-Type-Options', 'nosniff');
    try {
      const host = request.headers.host;
      const origin = request.headers.origin;
      if (!host || !/^(?:127\.0\.0\.1|localhost)(?::\d+)?$/.test(host) || (origin && origin !== `http://${host}`)) {
        throw new WorkspaceError(403, '本地工作区只接受同源请求。');
      }
      const url = new URL(request.url, `http://${host}`);
      if (url.pathname.startsWith('/api/')) return await api(request, response, url);
      if (request.method !== 'GET' && request.method !== 'HEAD') throw new WorkspaceError(405, '请求方法无效。');
      const pathname = decodeURIComponent(url.pathname);
      const file = resolve(staticRoot, '.' + (pathname === '/' ? '/index.html' : pathname));
      const type = typeByExtension[extname(file)];
      const within = target => { const path = relative(staticRoot, target); return !isAbsolute(path) && !path.startsWith('..'); };
      if (!type || !within(file) || !within(await realpath(file)) || !(await stat(file)).isFile()) throw new WorkspaceError(404, '找不到页面资源。');
      response.writeHead(200, { 'Content-Type': type });
      if (request.method === 'HEAD') response.end();
      else createReadStream(file).on('error', () => response.destroy()).pipe(response);
    } catch (error) {
      if (response.headersSent) { response.destroy(); return; }
      const status = error.status || (error.code === 'ENOENT' ? 404 : 500);
      if (status === 500) console.error(error);
      sendJson(response, status, { error: error.status ? error.message : status === 404 ? '文件已移走或不存在。' : '本地工作区读取失败，请稍后刷新。' });
    }
  });
  await new Promise((ready, fail) => { server.once('error', fail); server.listen(port, '127.0.0.1', ready); });
  const timer = setInterval(() => void refresh().catch(error => console.error('Workspace scan:', error.message)), 4_000);
  server.once('close', () => clearInterval(timer));
  return server;
}

if (require.main === module) {
  startPreview().then(server => console.log(`LabOps http://127.0.0.1:${server.address().port}/`)).catch(error => { console.error(error); process.exitCode = 1; });
}

module.exports = { startPreview };
