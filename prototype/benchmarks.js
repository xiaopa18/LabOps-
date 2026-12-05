(function () {
  const units = { gpu: 'GB/s', numa: 'GB/s', disk: 'MB/s' };

  function singleSample(host, kind, id) {
    if (kind === 'gpu') {
      const h100 = host.gpu[id].includes('H100');
      return { fp32: (h100 ? 56.4 : 18.2) - id * .25, fp16: (h100 ? 743 : 271) - id * 2.5, bw: (h100 ? 2784 : 1514) + id * 7 };
    }
    if (kind === 'numa') return { read: 146.2 - id * 2.3, write: 110.4 - id * 1.8 };
    const drive = host.drives.find(item => item.id === id);
    return { read: Math.round(drive.profile[0] * .92), write: Math.round(drive.profile[1] * .88) };
  }

  function pairSample(host, kind, source, target) {
    if (kind === 'gpu') {
      const local = host.gpuNuma?.[source] === host.gpuNuma?.[target];
      const h100 = host.gpu[source].includes('H100');
      return { bandwidth: (h100 ? (local ? 345 : 303) : 198) - source * 2.1 + target * 1.2 };
    }
    const distance = Math.abs(source - target);
    return { read: 105.8 - distance * 3.1 - source * .8, write: 79.9 - distance * 2.4 - target * .6 };
  }

  function restore(saved) {
    if (saved.deviceBenchmarks) return saved.deviceBenchmarks;
    const migrated = {};
    for (const [host, results] of Object.entries(saved.benchmarks || {})) {
      const entries = Number.isInteger(results.gpu) ? [results] : Object.values(results);
      for (const entry of entries) {
        if (Number.isInteger(entry.gpu)) migrated[`${host}/gpu/${entry.gpu}`] = { bw: Number(String(entry.bw).replaceAll(',', '')), time: entry.time };
      }
    }
    return migrated;
  }

  const format = (value, digits = 1) => Number.isFinite(value) ? value.toLocaleString('en-US', { maximumFractionDigits: digits }) : '—';
  window.LAB_BENCHMARKS = { units, singleSample, pairSample, restore, format };
}());
