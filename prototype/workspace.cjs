const fs = require('node:fs/promises');
const { createHash } = require('node:crypto');
const { basename, dirname, join, resolve } = require('node:path');
const seed = require('./data.js');
const { versionSnapshot, draftSnapshot } = require('./versions.js');

const protocolFiles = new Set(['version.json', 'commit.md', 'READY']);
const ignoredDirectories = new Set(['.git', '.venv', '__pycache__', 'build', 'node_modules']);
const missing = error => error.code === 'ENOENT' || error.code === 'ENOTDIR';
const safeLeaf = name => typeof name === 'string' && name.length > 0 && name !== '.' && name !== '..' &&
  !/[\\/:<>"|?*\u0000-\u001f]/.test(name) && !/[ .]$/.test(name) && !/^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(name);
const validVersion = value => safeLeaf(value) && /^[a-z0-9][a-z0-9._+\-]{0,79}$/i.test(value);
const digest = value => createHash('sha256').update(value).digest('hex');

class WorkspaceError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

async function stat(path) {
  try { return await fs.lstat(path); }
  catch (error) { if (missing(error)) return null; throw error; }
}

async function writeSnapshot(directory, snapshot) {
  await fs.mkdir(directory, { recursive: true });
  for (const [filename, content] of Object.entries(snapshot)) {
    const path = join(directory, filename);
    await fs.mkdir(dirname(path), { recursive: true });
    await fs.writeFile(path, content, { flag: 'wx' });
  }
}

async function seedWorkspace(root) {
  try { await fs.mkdir(root); }
  catch (error) { if (error.code === 'EEXIST') return; throw error; }
  await fs.copyFile(join(__dirname, 'AGENT_PROTOCOL.md'), join(root, 'AGENT_PROTOCOL.md'));
  for (const algorithm of seed.algorithms) {
    const directory = join(root, 'algos', algorithm.id);
    await fs.mkdir(join(directory, 'drafts'), { recursive: true });
    for (const version of algorithm.versions) {
      const target = join(directory, 'versions', version.id);
      await writeSnapshot(target, versionSnapshot(algorithm, version));
      await fs.writeFile(join(target, 'version.json'), JSON.stringify({ id: version.id, parent_id: version.parent, date: version.date, auto: Boolean(version.auto) }, null, 2));
      await fs.writeFile(join(target, 'commit.md'), version.note + '\n');
    }
  }
  const names = { 'D-024': 'search-layer', 'D-023': 'cost-guard', 'D-022': 'compact-neighbors' };
  for (const draft of seed.inbox.filter(item => item.type === 'version').reverse()) {
    const algorithm = seed.algorithms.find(item => item.id === draft.algo);
    const folder = join(root, 'algos', draft.algo, 'drafts', names[draft.id]);
    await writeSnapshot(folder, draftSnapshot(algorithm, draft));
    await fs.writeFile(join(folder, 'commit.md'), draft.summary + '\n');
  }
}

function openWorkspace(location) {
  const root = resolve(location);
  const algorithms = new Set(seed.algorithms.map(algorithm => algorithm.id));
  let archiveQueue = Promise.resolve();

  async function directory(...parts) {
    let path = root;
    if (!(await stat(path))?.isDirectory()) return null;
    for (const part of parts) {
      if (!safeLeaf(part)) return null;
      path = join(path, part);
      if (!(await stat(path))?.isDirectory()) return null;
    }
    return path;
  }

  async function smallText(path, maxBytes = 64 * 1024) {
    const info = await stat(path);
    return info?.isFile() && info.size <= maxBytes ? fs.readFile(path, 'utf8') : '';
  }

  async function codeTree(path) {
    const files = [], folders = [], stamps = [];
    const rootInfo = await stat(path);
    if (!rootInfo?.isDirectory()) throw new WorkspaceError(404, '版本目录已移走。');
    let changedAt = rootInfo.mtimeMs;
    async function visit(relative) {
      const here = join(path, relative);
      const entries = (await fs.readdir(here, { withFileTypes: true })).sort((a, b) => a.name.localeCompare(b.name));
      for (const entry of entries) {
        if (!safeLeaf(entry.name)) continue;
        const name = relative ? `${relative}/${entry.name}` : entry.name;
        const rootName = relative ? '' : entry.name.toLowerCase();
        if (protocolFiles.has(rootName) && rootName !== 'commit.md') continue;
        const info = await stat(join(path, name));
        if (info?.isDirectory() && !ignoredDirectories.has(entry.name)) {
          folders.push(name);
          stamps.push([name, '/']);
          await visit(name);
        } else if (info?.isFile()) {
          stamps.push([name, info.size, info.mtimeMs, info.ctimeMs, info.ino]);
          changedAt = Math.max(changedAt, info.mtimeMs);
          if (rootName !== 'commit.md') files.push({ name, size: info.size, mtime: info.mtimeMs });
        }
      }
    }
    await visit('');
    return { files, folders, changedAt, revision: digest(JSON.stringify(stamps)) };
  }

  async function listVersions(algo) {
    const versionRoot = await directory('algos', algo, 'versions');
    if (!versionRoot) return [];
    const entries = await fs.readdir(versionRoot, { withFileTypes: true });
    const versions = await Promise.all(entries.filter(entry => entry.isDirectory() && validVersion(entry.name)).map(async entry => {
      const path = join(versionRoot, entry.name);
      let metadata;
      try { metadata = JSON.parse(await smallText(join(path, 'version.json'))); }
      catch (error) { if (!(error instanceof SyntaxError)) throw error; }
      const info = await stat(path);
      if (!info?.isDirectory()) return null;
      const message = (await smallText(join(path, 'commit.md'))).trim();
      const date = typeof metadata?.date === 'string' ? metadata.date : new Date(info.mtimeMs).toLocaleDateString('en-US', { timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit' });
      const parent = validVersion(metadata?.parent_id) && metadata.parent_id !== entry.name ? metadata.parent_id : null;
      return { algo, id: entry.name, parent, date, message, note: message.split('\n')[0] || '已登记版本', auto: metadata?.auto === true,
        workspace: true, source: metadata?.source, changedAt: typeof metadata?.created_at === 'number' ? metadata.created_at : info.mtimeMs };
    }));
    return versions.filter(Boolean).sort((a, b) => a.changedAt - b.changedAt || a.id.localeCompare(b.id));
  }

  async function scan() {
    const versions = [], drafts = [];
    for (const algo of algorithms) {
      const recorded = await listVersions(algo);
      versions.push(...recorded);
      const draftRoot = await directory('algos', algo, 'drafts');
      if (!draftRoot) continue;
      const accepted = new Set(recorded.filter(version => version.source).map(version => `${version.source.folder}/${version.source.revision}`));
      for (const entry of await fs.readdir(draftRoot, { withFileTypes: true })) {
        if (!entry.isDirectory() || !safeLeaf(entry.name) || entry.name.startsWith('.')) continue;
        const folder = entry.name;
        const path = join(draftRoot, folder);
        try {
          const tree = await codeTree(path);
          if (!tree.files.length || accepted.has(`${folder}/${tree.revision}`)) continue;
          drafts.push({ algo, folder, file: `algos/${algo}/drafts/${folder}/`, revision: tree.revision, fileCount: tree.files.length,
            changedAt: tree.changedAt, summary: (await smallText(join(path, 'commit.md'))).trim() });
        } catch (error) { if (!missing(error) && error.status !== 404) throw error; }
      }
    }
    drafts.sort((a, b) => b.changedAt - a.changedAt || a.file.localeCompare(b.file));
    return { versions, drafts, scannedAt: Date.now() };
  }

  async function preview(algo, kind, name, expected) {
    const path = algorithms.has(algo) && await directory('algos', algo, kind, name);
    if (!path) throw new WorkspaceError(404, kind === 'drafts' ? '草稿目录已移走，请刷新收件箱。' : '找不到此前驱的本地版本目录。');
    const tree = await codeTree(path);
    if (expected && expected !== tree.revision) throw new WorkspaceError(409, '草稿目录已更新，正在刷新文件变更。');
    const items = [];
    let remaining = 192 * 1024;
    for (const file of tree.files) {
      if (file.size > 8 * 1024 * 1024) {
        items.push([file.name, { reason: '文件过大，已登记路径。', size: file.size, lastModified: file.mtime }]);
        continue;
      }
      const bytes = await fs.readFile(join(path, file.name));
      if (bytes.length <= Math.min(remaining, 96 * 1024)) {
        let content;
        try { content = new TextDecoder('utf-8', { fatal: true }).decode(bytes); } catch { /* Compare non-UTF-8 by digest. */ }
        if (content !== undefined && !content.includes('\0')) { items.push([file.name, content]); remaining -= bytes.length; continue; }
      }
      items.push([file.name, { digest: digest(bytes), reason: '二进制、非 UTF-8 或超限文件已按内容指纹比较。' }]);
    }
    if ((await codeTree(path)).revision !== tree.revision) throw new WorkspaceError(409, '读取期间目录发生变化，请刷新后核对。');
    return { snapshot: Object.fromEntries(items), revision: tree.revision };
  }

  async function archive({ algo, folder, parent, version, revision, parentRevision, message }) {
    if (!algorithms.has(algo) || !safeLeaf(folder) || !validVersion(parent) || !validVersion(version) ||
        typeof revision !== 'string' || typeof parentRevision !== 'string' || typeof message !== 'string' || message.length > 12_000) {
      throw new WorkspaceError(400, '请检查前驱和新版本号。提交说明最多 12000 字。');
    }
    const versions = await listVersions(algo);
    const duplicate = versions.find(item => item.id.toLowerCase() === version.toLowerCase());
    const alreadyArchived = versions.find(item => item.source?.folder === folder && item.source.revision === revision);
    if (alreadyArchived?.id === version && alreadyArchived.parent === parent) return { ...alreadyArchived, path: `algos/${algo}/versions/${version}/` };
    if (duplicate || alreadyArchived) throw new WorkspaceError(409, duplicate ? '此算法已经有该版本号，请填写新版本号。' : `这份草稿已归档为 ${alreadyArchived.id}。`);
    const parentDir = await directory('algos', algo, 'versions', parent);
    const draftDir = await directory('algos', algo, 'drafts', folder);
    if (!parentDir || !draftDir) throw new WorkspaceError(409, '前驱或草稿目录已变更，请刷新收件箱。');
    const tree = await codeTree(draftDir);
    if (!tree.files.length || tree.revision !== revision || (await codeTree(parentDir)).revision !== parentRevision) {
      throw new WorkspaceError(409, '草稿或前驱已更新，请核对最新 Diff 后提交。');
    }

    const versionRoot = dirname(parentDir);
    const target = join(versionRoot, version);
    const stage = await fs.mkdtemp(join(versionRoot, '.archive-'));
    try {
      for (const folder of tree.folders) await fs.mkdir(join(stage, folder), { recursive: true });
      for (const file of tree.files) await fs.copyFile(join(draftDir, file.name), join(stage, file.name));
      if (tree.revision !== (await codeTree(draftDir)).revision || parentRevision !== (await codeTree(parentDir)).revision) {
        throw new WorkspaceError(409, '归档时文件发生改动，请核对最新 Diff 后提交。');
      }
      const now = Date.now();
      const note = message.trim() || `更新 ${version}`;
      const metadata = { id: version, parent_id: parent, source: { folder, revision }, created_at: now };
      await fs.writeFile(join(stage, 'version.json'), JSON.stringify(metadata, null, 2) + '\n');
      await fs.writeFile(join(stage, 'commit.md'), note + '\n');
      for (const name of [...tree.files.map(file => file.name), 'version.json', 'commit.md']) await fs.chmod(join(stage, name), 0o444);
      if (await stat(target)) throw new WorkspaceError(409, '此算法已经有该版本号，请填写新版本号。');
      await fs.rename(stage, target);
      return { id: version, parent, algo, message: note, path: `algos/${algo}/versions/${version}/` };
    } finally {
      if (dirname(stage) === versionRoot && basename(stage).startsWith('.archive-') && await stat(stage)) {
        await fs.rm(stage, { recursive: true, force: true, maxRetries: 2 });
      }
    }
  }

  async function readOutput(value) {
    const match = /^runs\/([a-z0-9._-]+)\/output\/?$/i.exec(value || '');
    const path = match && await directory('runs', match[1], 'output');
    const failure = () => new WorkspaceError(404, `请在 ${value || 'output_path'} 放置 metrics.json 和 result.csv。`);
    if (!path) throw failure();
    const metricsPath = join(path, 'metrics.json'), csvPath = join(path, 'result.csv');
    const [metricsInfo, csvInfo] = await Promise.all([stat(metricsPath), stat(csvPath)]);
    if (!metricsInfo?.isFile() || !csvInfo?.isFile()) throw failure();
    const limit = 256 * 1024;
    if (metricsInfo.size > limit) throw new WorkspaceError(422, 'metrics.json 超出原型的摘要预览大小。');
    let metricsDocument;
    try { metricsDocument = JSON.parse((await fs.readFile(metricsPath, 'utf8')).replace(/^\uFEFF/, '')); }
    catch (error) { if (!(error instanceof SyntaxError)) throw error; throw new WorkspaceError(422, '无法解析 metrics.json。'); }
    const summary = metricsDocument?.summary;
    if (!summary || typeof summary !== 'object' || Array.isArray(summary) || Object.values(summary).some(value => value !== null && !['number', 'string', 'boolean'].includes(typeof value))) {
      throw new WorkspaceError(422, 'metrics.json 需要一个由标量值组成的 summary 对象。');
    }
    const handle = await fs.open(csvPath, 'r');
    try {
      const { buffer, bytesRead } = await handle.read(Buffer.alloc(Math.min(csvInfo.size, limit)), 0, Math.min(csvInfo.size, limit), 0);
      return { metricsDocument, metrics: summary, resultCsv: buffer.subarray(0, bytesRead).toString('utf8'), csvTruncated: csvInfo.size > limit };
    } finally { await handle.close(); }
  }

  return { scan, preview, readOutput, archive(input) {
    const result = archiveQueue.then(() => archive(input));
    archiveQueue = result.catch(() => {});
    return result;
  } };
}

module.exports = { openWorkspace, seedWorkspace, WorkspaceError };
