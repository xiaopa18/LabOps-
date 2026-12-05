(function () {
  const isNode = typeof module === 'object' && module.exports;
  const seed = isNode ? require('./data.js') : window.LAB_DATA;
  const lines = (...values) => values.join('\n') + '\n';
  const rootFiles = {
    'vector-hnsw': {
      'include/search.hpp': lines('#pragma once', '', 'struct SearchOptions {', '  int search_width = 32;', '};'),
      'src/search.cpp': lines('#include "search.hpp"', '', 'void HNSW::search_layer(const Vector& q, int ef) {', '  CandidateHeap candidates;', '  const auto search_width = 32;', '  expand_candidates(q, search_width, candidates);', '}'),
      'src/graph.cpp': lines('void Graph::add_neighbor(int id) {', '  neighbors.push_back(id);', '}'),
      'config/legacy_options.ini': lines('[search]', 'width=32')
    },
    'query-optimizer': { 'optimizer/cost.py': lines('def estimate_cost(rows, io):', '    return rows + io') },
    'lsm-tuning': { 'src/compaction.cpp': lines('auto compaction = CompactionStrategy::Leveled;') }
  };

  function applySampleChange(snapshot, revision) {
    const files = { ...snapshot };
    const replace = (path, from, to) => { if (typeof files[path] === 'string') files[path] = files[path].replace(from, to); };
    switch (revision) {
      case 'v0.4.0':
        replace('src/search.cpp', 'search_width = 32', 'search_width = ef');
        files['include/search.hpp'] = lines('#pragma once', '', 'struct SearchOptions {', '  int search_width;', '};');
        break;
      case 'v0.4.1':
        replace('src/search.cpp', '  expand_candidates(', '  visited_.reset();\n  expand_candidates(');
        delete files['config/legacy_options.ini'];
        files['tests/search_smoke.cpp'] = lines('#include "search.hpp"', '', 'TEST(HNSW, ReturnsNearestCandidates) {', '  EXPECT_EQ(run_query(), expected_neighbors());', '}');
        break;
      case 'v0.4.0-auto.1':
        replace('src/search.cpp', 'search_width = ef;', 'search_width = ef * 2;');
        break;
      case 'D-024':
        replace('src/search.cpp', '  const auto search_width = ef;', '  candidates.reserve(ef * 2);\n  const auto search_width = std::min(ef, max_width_);');
        files['include/search.hpp'] = lines('#pragma once', '', 'struct SearchOptions {', '  int max_width = 128;', '  bool reserve_candidates = true;', '};');
        break;
      case 'D-022':
        replace('src/graph.cpp', '  neighbors.push_back(id);', '  const auto compact_id = checked_cast<uint16_t>(id);\n  neighbors.push_back(compact_id);');
        break;
      case 'v1.2.0':
        files['optimizer/cost.py'] = lines('def estimate_cost(rows, io):', '    return io / rows');
        break;
      case 'D-023':
        files['optimizer/cost.py'] = lines('def estimate_cost(rows, io):', '    return io / max(1, rows)');
        break;
      case 'auto':
        replace('src/search.cpp', /search_width = [^;]+;/, 'search_width = std::min(ef, 128);');
        break;
    }
    return files;
  }

  function versionSnapshot(algorithm, version, seen = new Set()) {
    if (!version || seen.has(version.id)) return {};
    if (version.snapshot) return version.snapshot;

    seen.add(version.id);
    const sample = seed.algorithms.find(item => item.id === algorithm.id)?.versions.find(item => item.id === version.id);
    const oldDraft = seed.inbox.find(item => item.id === version.draft && item.type === 'version');
    const parentId = sample?.parent ?? oldDraft?.parent ?? version.parent;
    const parent = algorithm.versions.find(item => item.id === parentId);
    const before = parent ? versionSnapshot(algorithm, parent, seen) : (rootFiles[algorithm.id] || {});
    return applySampleChange(before, oldDraft?.id || (version.auto && version.draft ? 'auto' : version.id));
  }

  function draftSnapshot(algorithm, draft, auto = false) {
    if (draft.snapshot) return draft.snapshot;
    const sample = seed.inbox.find(item => item.id === draft.id && item.type === 'version');
    const parentId = sample?.parent || draft.parent;
    const parent = algorithm.versions.find(item => item.id === parentId);
    return applySampleChange(versionSnapshot(algorithm, parent), auto ? 'auto' : draft.id);
  }

  function textLines(text) {
    if (!text) return [];
    const parts = text.replace(/\r\n/g, '\n').split('\n');
    if (parts.at(-1) === '') parts.pop();
    return parts;
  }

  function withContext(rows) {
    if (rows.length < 180) return rows;
    const compact = [];
    let index = 0;
    while (index < rows.length) {
      if (rows[index][0] !== 'same') { compact.push(rows[index++]); continue; }
      const start = index;
      while (index < rows.length && rows[index][0] === 'same') index++;
      const length = index - start;
      if (length < 12) compact.push(...rows.slice(start, index));
      else compact.push(...rows.slice(start, start + 3), ['gap', null, null, length - 6], ...rows.slice(index - 3, index));
    }
    return compact;
  }

  function compareLines(before, after) {
    const a = textLines(before), b = textLines(after);
    let start = 0, endA = a.length, endB = b.length;
    while (start < endA && start < endB && a[start] === b[start]) start++;
    while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) { endA--; endB--; }
    const n = endA - start, m = endB - start;
    if (n * m > 1_000_000 || n + m > 4_000) return null;

    const lcs = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
    for (let i = n - 1; i >= 0; i--) {
      for (let j = m - 1; j >= 0; j--) {
        lcs[i][j] = a[start + i] === b[start + j] ? 1 + lcs[i + 1][j + 1] : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
      }
    }

    const rows = [];
    let added = 0, removed = 0, i = 0, j = 0;
    for (let index = 0; index < start; index++) rows.push(['same', index + 1, index + 1, a[index]]);
    while (i < n || j < m) {
      if (i < n && j < m && a[start + i] === b[start + j]) {
        rows.push(['same', start + i + 1, start + j + 1, a[start + i]]); i++; j++;
      } else if (i < n && (j === m || lcs[i + 1][j] >= lcs[i][j + 1])) {
        rows.push(['minus', start + i + 1, null, a[start + i]]); i++; removed++;
      } else {
        rows.push(['plus', null, start + j + 1, b[start + j]]); j++; added++;
      }
    }
    for (let index = 0; index < a.length - endA; index++) {
      rows.push(['same', endA + index + 1, endB + index + 1, a[endA + index]]);
    }
    return { rows: withContext(rows), added, removed };
  }

  function fileChange(path, oldFile, newFile) {
    if (oldFile === newFile || (oldFile?.digest && oldFile.digest === newFile?.digest)) return null;
    const status = oldFile === undefined ? 'added' : newFile === undefined ? 'deleted' : 'modified';
    const oldText = oldFile === undefined ? '' : oldFile;
    const newText = newFile === undefined ? '' : newFile;
    if (typeof oldText !== 'string' || typeof newText !== 'string') {
      const reason = oldText?.reason || newText?.reason;
      const uncertain = [oldFile, newFile].some(file => file && typeof file === 'object' && !file.digest);
      return { path, status: status === 'modified' && uncertain ? 'uncompared' : status, reason: reason || '此文件没有文本预览。' };
    }
    const diff = compareLines(oldText, newText);
    if (!diff) return { path, status, reason: '变更范围较大，原型未生成逐行预览。' };
    if (status === 'modified' && !diff.added && !diff.removed) {
      return { path, status, added: 0, removed: 0, reason: '仅行尾格式发生变化。' };
    }
    return { path, status, ...diff };
  }

  function diffFiles(before, after) {
    const paths = [...new Set([...Object.keys(before), ...Object.keys(after)])].sort();
    return paths.map(path => fileChange(path, Object.hasOwn(before, path) ? before[path] : undefined, Object.hasOwn(after, path) ? after[path] : undefined)).filter(Boolean);
  }

  function totals(files) {
    return files.reduce((sum, file) => ({
      added: sum.added + (file.added || 0),
      removed: sum.removed + (file.removed || 0),
      partial: sum.partial || file.added === undefined
    }), { added: 0, removed: 0, partial: false });
  }

  const versions = { versionSnapshot, draftSnapshot, diffFiles, totals };
  if (isNode) module.exports = versions;
  else window.LAB_VERSIONS = versions;
}());
