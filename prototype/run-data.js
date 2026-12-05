(function () {
  const resourceKeys = new Set(['server', 'gpu_count', 'numa_count', 'numa_ids', 'exclusive_numa']);
  const isRecord = value => value !== null && typeof value === 'object' && !Array.isArray(value);
  const positiveRange = (value, max) => Number.isInteger(value) && value >= 0 && value <= max;

  function readResources(resources, host) {
    if (!isRecord(resources) || Object.keys(resources).some(key => !resourceKeys.has(key))) throw Error('resources 只接受 server、gpu_count、numa_count、numa_ids 和兼容字段 exclusive_numa。');
    const hasCount = Object.hasOwn(resources, 'numa_count');
    const hasIds = Object.hasOwn(resources, 'numa_ids');
    const legacy = Object.hasOwn(resources, 'exclusive_numa');
    if (!hasCount && !hasIds && !legacy) throw Error('请用 numa_count 指定需要独占的 NUMA 节点数，0 表示共享 CPU。');
    if (legacy && typeof resources.exclusive_numa !== 'boolean') throw Error('exclusive_numa 必须是布尔值。');
    const ids = hasIds ? resources.numa_ids : null;
    if (hasIds && (!Array.isArray(ids) || ids.some(id => !positiveRange(id, host.numa.length - 1)) || new Set(ids).size !== ids.length)) throw Error('numa_ids 必须是目标服务器上存在且不重复的 NUMA 节点编号数组。');
    const count = hasCount ? resources.numa_count : ids?.length ?? Number(resources.exclusive_numa);
    if (!positiveRange(count, host.numa.length)) throw Error(`numa_count 必须是 0 至 ${host.numa.length} 的整数。`);
    if (ids && ids.length !== count) throw Error('numa_ids 的长度必须等于 numa_count。');
    if (legacy && resources.exclusive_numa !== (count > 0)) throw Error('exclusive_numa 与请求的 NUMA 节点数冲突。');
    if (!positiveRange(resources.gpu_count, host.gpu.length)) throw Error(`gpu_count 必须是 0 至 ${host.gpu.length} 的整数。`);
    return { server: host.id, gpu: resources.gpu_count, numaCount: count, ...(ids ? { requestedNumaIds: [...ids] } : {}) };
  }

  const requestedNumaCount = job => job.numaCount ?? Number(Boolean(job.numa));
  function boundIds(run, kind) {
    const stored = run[kind === 'NUMA' ? 'numaIds' : 'gpuIds'];
    if (Array.isArray(stored)) return stored;
    if (kind === 'NUMA' && Number.isInteger(run.numaId)) return [run.numaId];
    const match = new RegExp(`(?:^|/\\s*)${kind} (\\d+(?:,\\s*\\d+)*)`).exec(run.binding || '');
    return match ? match[1].split(',').map(Number) : [];
  }

  function bindingLabel(numaIds, gpuIds) {
    const cpu = numaIds.length ? 'NUMA ' + numaIds.join(', ') : '共享 CPU';
    return gpuIds.length ? cpu + ' / GPU ' + gpuIds.join(', ') : cpu;
  }

  const outputPath = run => run.outputPath || `runs/${run.id}/output/`;

  function sampleCsv(run) {
    if (!Object.keys(run.metrics || {}).length) return '';
    if (run.algo === 'vector-hnsw') {
      const qps = run.metrics.QPS || 17000;
      const latency = run.metrics['P99 (ms)'] || 4;
      const recall = run.metrics['Recall@10'] || .97;
      const rows = Array.from({ length: 36 }, (_, index) => {
        const measured = latency * (.31 + (index % 13) * .042);
        return `${index + 1},${(recall + ((index % 7) - 3) * .002).toFixed(3)},${measured.toFixed(2)},${Math.round(qps * (.94 + (index % 5) * .023))}`;
      });
      return ['query_id,recall_at_10,latency_ms,batch_qps', ...rows].join('\n');
    }
    if (run.algo === 'query-optimizer') {
      const rows = Array.from({ length: 36 }, (_, index) => {
        const latency = (run.metrics['P99 (ms)'] || 55) * (.3 + (index % 12) * .054);
        return `Q${String(index + 1).padStart(2, '0')},"${index % 2 ? 'hash, join' : 'index scan'}",${latency.toFixed(2)}`;
      });
      return ['query_id,plan,latency_ms', ...rows].join('\n');
    }
    return Object.entries(run.metrics).reduce((csv, [key, value]) => csv + `\n"${key.replaceAll('"', '""')}",${value}`, 'metric,value');
  }

  function csvTable(source, truncated = false) {
    if (!source) return { headers: [], rows: [] };
    const text = source.replace(/^\uFEFF/, '');
    const records = [];
    let row = [], field = '', quoted = false, touched = false;
    for (let index = 0; index < text.length; index++) {
      const c = text[index];
      if (quoted) {
        if (c === '"' && text[index + 1] === '"') { field += '"'; index++; }
        else if (c === '"') quoted = false;
        else field += c;
        continue;
      }
      if (c === '"' && field === '') { quoted = true; touched = true; continue; }
      if (c === ',') { row.push(field); field = ''; touched = true; continue; }
      if (c === '\n' || c === '\r') {
        if (c === '\r' && text[index + 1] === '\n') index++;
        records.push([...row, field]); row = []; field = ''; touched = false; continue;
      }
      field += c;
      touched = true;
    }
    if (quoted && !truncated) throw Error('result.csv 中有未闭合的引号。');
    if (touched && !truncated) records.push([...row, field]);
    const headers = records.shift() || [];
    const count = records.reduce((max, cells) => Math.max(max, cells.length), headers.length);
    return { headers: Array.from({ length: count }, (_, i) => headers[i] || `列 ${i + 1}`), rows: records };
  }

  window.LAB_RUN_DATA = { readResources, requestedNumaCount, boundIds, bindingLabel, outputPath, sampleCsv, csvTable };
}());
