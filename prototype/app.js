(function () {
  const { createApp, ref, unref, reactive, computed, watch, nextTick, onMounted, onUnmounted } = Vue;
  const seed = window.LAB_DATA;
  const { singleSample, pairSample, restore: restoreBenchmarks, format: benchFormat } = window.LAB_BENCHMARKS;
  const { versionSnapshot, draftSnapshot, diffFiles, totals: diffTotals } = window.LAB_VERSIONS;
  const { workspaceRequest } = window.LAB_WORKSPACE_FILES;
  const { readResources, requestedNumaCount, boundIds, bindingLabel, outputPath, sampleCsv, csvTable } = window.LAB_RUN_DATA;
  const { datasetTree, fileStatuses } = window.LAB_UI;

  const nav = [
    { id: 'inbox', icon: 'inbox', label: '待审阅收件箱' },
    { id: 'workspaces', icon: 'folder', label: '工作区管理' },
    { id: 'servers', icon: 'server', label: '服务器管理' },
    { id: 'algorithms', icon: 'box', label: '算法库' },
    { id: 'datasets', icon: 'database', label: '数据集' },
    { id: 'runs', icon: 'list', label: '实验运行' },
    { id: 'reports', icon: 'file-text', label: '报告归档' }
  ];
  function parseRoute(hash) {
    const [path, search] = hash.replace(/^#/, '').split('?');
    const [raw, slug, extra] = path.split('/');
    const base = ({ compute: 'servers', library: 'algorithms', results: 'runs' })[raw] || raw;
    const decode = value => { try { return decodeURIComponent(value || ''); } catch { return ''; } };
    if (base === 'inbox' && slug && extra === 'diff') {
      const query = new URLSearchParams(search);
      return { view: 'draft-diff', parent: base, id: decode(slug), from: query.get('base') || '', file: query.get('file') || '' };
    }
    if (base === 'benchmarks') return { view: 'benchmarks', parent: 'servers' };
    if (base === 'runs' && slug === 'compare') return { view: 'comparison', parent: base, id: decode(extra) };
    if (base === 'runs' && slug) return { view: 'run', parent: base, id: decode(slug) };
    if (base === 'algorithms' && slug && extra === 'versions') return { view: 'versions', parent: base, id: decode(slug) };
    if (base === 'algorithms' && slug && extra === 'diff') {
      const query = new URLSearchParams(search);
      return { view: 'version-diff', parent: base, id: decode(slug), from: query.get('base') || '', to: query.get('head') || '' };
    }
    if (base === 'datasets' && slug) return { view: 'dataset', parent: base, id: decode(slug) };
    if (base === 'reports' && slug) return { view: 'report', parent: base, id: decode(slug) };
    const home = nav.some(item => item.id === base) ? base : 'inbox';
    return { view: home, parent: home };
  }
  const protocol = [['algos/<算法ID>/drafts/<草稿目录>/', '自动发现，含新版代码和可选的 commit.md'], ['algos/<算法ID>/versions/<版本ID>/', '提交后由系统归档代码、前驱和说明'], ['datasets/', 'README.md、目录树、meta.json 与服务器路径'], ['tasks/drafts/', '待人工确认的任务 JSON'], ['tasks/auto_inbox/', '自主探索模式下的任务入口'], ['runs/<运行ID>/output/', 'output_path 下的 metrics.json 和 result.csv'], ['reports/', '外部 AI 写入的分析报告']];
  const chartColors = ['#0052d9', '#41878d', '#6b7684', '#ac6e37'];
  const clone = value => JSON.parse(JSON.stringify(value));
  const pretty = value => JSON.stringify(value, null, 2);
  const isObject = value => value !== null && typeof value === 'object' && !Array.isArray(value);
  const parseTags = value => [...new Set(value.split(/[,，]/).map(tag => tag.trim()).filter(Boolean))];
  const timestamp = () => new Date().toLocaleTimeString('zh-CN', { hour12: false });
  const dateStamp = () => {
    const now = new Date();
    return `${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')} ${timestamp().slice(0, 5)}`;
  };
  const statusColor = status => ({ '已完成': 'green', '运行中': 'green', '排队中': 'amber', '失败': 'red', '已取消': 'neutral' })[status] || 'neutral';
  const commonMode = { active: false, limit: 3, timeout: 30, allowed: [], numa: [], gpu: [], submitted: 0, last: '' };
  const storageKey = 'labops-prototype-v1';
  const defaultHost = seed.servers[0].id;
  const cpuThreshold = 25;
  const gpuThreshold = 10;
  const versionIdPattern = /^(?!(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$))[a-z0-9][a-z0-9._+\-]{0,79}$/i;
  const timeFormat = { hour12: false, timeZone: 'Asia/Shanghai' };
  function loadState() {
    try { return JSON.parse(localStorage.getItem(storageKey)) || {}; } catch { return {}; }
  }

  function restoreServers(saved) {
    const restored = saved.servers || [];
    return [...seed.servers.map(sample => {
      const existing = restored.find(server => server.id === sample.id);
      if (!existing) return clone(sample);
      const server = { ...clone(sample), ...existing };
      if (sample.gpu.length === existing.gpu.length && !existing.gpuMemory) server.gpu = [...sample.gpu];
      return server;
    }), ...restored.filter(server => !seed.servers.some(sample => sample.id === server.id))];
  }

  function restoreDatasets(saved) {
    if (!saved.datasets) return clone(seed.datasets);
    const prior = {
      deep10m: ['base.fbin\nquery.fbin\ntruth.ibin', '读取二进制文件头中的样本数和维度，随后按 float32 分块加载。'],
      job: ['imdb.csv\nqueries.sql\nschema.sql', '先执行 schema.sql，再导入 CSV，按照 queries.sql 中的顺序执行查询。']
    };
    return saved.datasets.map(dataset => {
      const sample = seed.datasets.find(item => item.id === dataset.id);
      const path = sample?.paths[defaultHost];
      const migrated = !saved.hardwareLayout && path && !Object.hasOwn(dataset.paths, defaultHost) ? { ...dataset, paths: { ...dataset.paths, [defaultHost]: path } } : dataset;
      if (!sample || migrated.tree !== prior[dataset.id]?.[0]) return migrated;
      return { ...migrated, tree: sample.tree, loading: migrated.loading === prior[dataset.id][1] ? sample.loading : migrated.loading };
    });
  }

  const app = createApp({ setup() {
    const saved = loadState();
    const algorithms = ref(saved.algorithms || clone(seed.algorithms));
    const datasets = ref(restoreDatasets(saved));
    const servers = ref(restoreServers(saved));
    const pending = ref((saved.pending || clone(seed.inbox)).map(draft => draft.type === 'version' && !draft.inlineReview ?
      { ...draft, parent: '', version: '', inlineReview: true } : draft));
    const dismissedDrafts = ref(saved.dismissedDrafts || {});
    const queueSamples = new Map(seed.queues.map(job => [job.id, job]));
    const queues = ref(saved.queues?.map(job => ({ ...clone(queueSamples.get(job.id) || {}), ...job })) || clone(seed.queues));
    const runs = ref(saved.runs || clone(seed.runs));
    const deviceBenchmarks = ref(restoreBenchmarks(saved));
    const pairBenchmarks = ref(saved.pairBenchmarks || {});
    const workspaces = ref(saved.workspaces || seed.groups.map(tag => ({ id: tag, name: tag, tags: [tag] })));
    const probeInterval = ref(saved.probeInterval || 30);
    const probeTime = ref('最近探测 14:38:12');
    const nextRun = ref(saved.nextRun || 111);
    const mode = reactive({ ...clone(commonMode), ...saved.mode });
    const group = ref(workspaces.value.some(item => item.id === saved.group) ? saved.group : '');
    const inboxFilter = ref('all'), selectedId = ref('D-024'), reviewLayout = ref('unified');
    const algorithmSearch = ref(''), datasetSearch = ref('');
    const selectedHostId = ref(defaultHost), resourceView = ref('all'), focusedNuma = ref(null), showProbeDetails = ref(false), probing = ref(false);
    const showDeviceResults = ref(true), benchmarkNotice = ref('');
    const crossKind = ref('gpu'), crossSource = ref(null), crossTarget = ref(null), crossMessage = ref(''), copiedPath = ref('');
    const reviewGrid = ref(null), inboxWidth = ref(null), resizingInbox = ref(false);
    const algorithmId = ref('vector-hnsw'), versionSelection = ref('v0.4.1'), runStatus = ref(''), runHost = ref(''), comparison = ref([]);
    const mobileNav = ref(false), modal = ref(null), toast = ref(''), detailTab = ref(''), chartMetric = ref('');
    const taskJson = ref(''), taskFeedback = ref(''), taskValid = ref(false);
    const modeForm = ref({}), modeError = ref(''), serverForm = ref({}), serverError = ref('');
    const workspaceForm = ref({}), workspaceError = ref('');
    const program = ref({}), programError = ref('');
    const compareLayout = ref('unified');
    const datasetForm = ref({}), datasetError = ref(''), autoScenario = ref('normal');
    const folderStatus = ref('正在连接 exp_workspace/'), folderError = ref(''), workspaceOnline = ref(false), scanningFolder = ref(false);
    const reviewNotice = ref(''), submittedVersion = ref(null), submittingVersion = ref(false);
    const liveDrafts = ref([]), versionFiles = reactive(new Map());
    const csvPage = ref(1), csvPageSize = 25;
    const outputReading = ref(false), outputFeedback = ref('');
    let workspaceTimer, activeScan;
    let toastTimer, probeTimer, probeFeedbackTimer, copyTimer;
    let paneFrame = 0, paneTarget = 0, paneVelocity = 0, paneTime = 0, paneStart = null;
    const route = ref(parseRoute(location.hash));
    const view = computed(() => route.value.view);
    const page = computed(() => nav.find(item => item.id === route.value.parent));
    const algoName = id => algorithms.value.find(a => a.id === id)?.name || id;
    const datasetName = id => datasets.value.find(d => d.id === id)?.name || id;
    const runDataset = run => run.datasetLabel || datasetName(run.dataset);
    const runMachine = run => Object.hasOwn(run, 'executedOn') ? run.executedOn : ['已取消', '排队中'].includes(run.state) ? null : run.server;
    const tags = computed(() => [...new Set([...seed.groups, ...algorithms.value.flatMap(a => a.tags), ...datasets.value.flatMap(d => d.tags), ...workspaces.value.flatMap(item => item.tags)])]);
    const matchesTags = (itemTags, required) => required.every(tag => itemTags.includes(tag));
    const groupTags = id => workspaces.value.find(item => item.id === id)?.tags || [];
    const matchesGroup = (itemTags, id = group.value) => matchesTags(itemTags, groupTags(id));
    function jobMatchesGroup(job, id = group.value) {
      if (!id) return true;
      const algorithm = algorithms.value.find(item => item.id === job.algo);
      const dataset = datasets.value.find(item => item.id === job.dataset);
      return matchesGroup(algorithm?.tags || job.tags || [], id) && (!job.dataset || matchesGroup(dataset?.tags || [], id));
    }
    const inboxItems = computed(() => [...liveDrafts.value.filter(item => dismissedDrafts.value[item.id] !== item.revision),
      ...pending.value.filter(item => !workspaceOnline.value || item.type !== 'version')]);
    const filteredInbox = computed(() => inboxItems.value.filter(item => jobMatchesGroup(item)));
    const visibleInbox = computed(() => filteredInbox.value.filter(item => inboxFilter.value === 'all' || item.type === inboxFilter.value));
    const selected = computed(() => view.value === 'draft-diff' ? inboxItems.value.find(item => item.id === route.value.id && item.type === 'version') :
      visibleInbox.value.find(item => item.id === selectedId.value) || visibleInbox.value[0]);
    const overview = computed(() => [
      { id: 'all', label: '待审草稿', value: filteredInbox.value.length, icon: 'inbox' },
      { id: 'version', label: '代码版本', value: filteredInbox.value.filter(item => item.type === 'version').length, icon: 'branch' },
      { id: 'task', label: '实验任务', value: filteredInbox.value.filter(item => item.type === 'task').length, icon: 'play' }
    ]);
    const selectedHost = computed(() => servers.value.find(host => host.id === selectedHostId.value) || servers.value[0]);
    const runningByHost = computed(() => {
      const byHost = new Map();
      for (const job of queues.value.filter(item => item.state === '运行中')) {
        if (!byHost.has(job.server)) byHost.set(job.server, { numa: new Map(), gpu: new Map() });
        const entry = byHost.get(job.server);
        for (const id of boundIds(job, 'NUMA')) entry.numa.set(id, job.id);
        for (const id of boundIds(job, 'GPU')) entry.gpu.set(id, job.id);
      }
      return byHost;
    });
    const ownerOf = (host, kind, id) => runningByHost.value.get(host.id)?.[kind].get(id);
    const numaFree = (host, id) => host.ready && host.numa[id].cpu < cpuThreshold && !ownerOf(host, 'numa', id);
    const gpuFree = (host, id) => host.ready && host.gpuBusy[id] < gpuThreshold && !ownerOf(host, 'gpu', id);
    const availableGpu = host => host.gpu.filter((_, id) => gpuFree(host, id)).length;
    const gpuOnNuma = (host, id) => (host.gpuNuma || []).flatMap((node, gpu) => node === id ? [gpu] : []);
    const gpuMemoryPercent = memory => memory ? Math.round(memory.used / memory.capacity * 100) : undefined;
    const gpuMemoryLabel = memory => memory ? `${memory.used} / ${memory.capacity} GB` : '';
    const resourceTabs = computed(() => [{ id: 'all', label: '全部资源' }, { id: 'numa', label: `NUMA ${selectedHost.value.numa.length}` }, { id: 'gpu', label: `GPU ${selectedHost.value.gpu.length}` }, { id: 'disk', label: `磁盘 ${selectedHost.value.drives?.length || 0}` }]);
    const deviceLabel = (kind, id) => ({ gpu: `GPU ${id}`, numa: `NUMA ${id}`, disk: `/dev/${id}` })[kind];
    const deviceResult = (host, kind, id) => deviceBenchmarks.value[`${host.id}/${kind}/${id}`];
    function benchAvailable(host, kind, id) {
      if (!host.ready) return false;
      if (kind === 'gpu') return gpuFree(host, id);
      if (kind === 'numa') return Boolean(host.numa[id]) && !ownerOf(host, kind, id);
      return host.drives?.some(drive => drive.id === id);
    }
    const hostHasResults = computed(() => Object.keys(deviceBenchmarks.value).some(key => key.startsWith(selectedHost.value.id+'/')));
    const crossIds = computed(() => selectedHost.value.ready ? selectedHost.value[crossKind.value].map((_, id) => id) : []);
    const crossAvailable = computed(() => crossIds.value.filter(id => benchAvailable(selectedHost.value, crossKind.value, id)));
    const pairKey = (source, target) => `${selectedHost.value.id}/${crossKind.value}/${source}/${target}`;
    const pairResult = (source, target) => pairBenchmarks.value[pairKey(source, target)];
    const selectedPair = computed(() => pairResult(crossSource.value, crossTarget.value));
    const pairValid = computed(() => crossIds.value.includes(crossSource.value) && crossIds.value.includes(crossTarget.value) && crossSource.value !== crossTarget.value);
    function selectPair(source, target) { crossSource.value = source; crossTarget.value = target; crossMessage.value = ''; }
    function resetPair() {
      const choices = crossAvailable.value.length >= 2 ? crossAvailable.value : crossIds.value;
      selectPair(choices[0] ?? null, choices[1] ?? null);
    }
    function testPairs(batch) {
      const pairs = batch ? crossAvailable.value.flatMap(source => crossAvailable.value.filter(target => target !== source).map(target => [source, target])) : [[crossSource.value, crossTarget.value]];
      if (!batch && !pairValid.value) return;
      if (!batch && !pairs[0].every(id => crossAvailable.value.includes(id))) { crossMessage.value = '当前组合含正在占用的设备，请选择可用设备。'; return; }
      const time = dateStamp();
      for (const [source, target] of pairs) pairBenchmarks.value[pairKey(source, target)] = { ...pairSample(selectedHost.value, crossKind.value, source, target), time };
      crossMessage.value = pairs.length ? `已保存 ${pairs.length} 个有向组合的模拟结果。` : '当前没有可测的设备组合。';
    }
    const visibleAlgorithms = computed(() => algorithms.value.filter(a => matchesGroup(a.tags) && `${a.name} ${a.lang} ${a.tags.join(' ')}`.toLowerCase().includes(algorithmSearch.value.trim().toLowerCase())));
    const visibleDatasets = computed(() => datasets.value.filter(d => matchesGroup(d.tags) && `${d.name} ${d.type} ${d.tags.join(' ')}`.toLowerCase().includes(datasetSearch.value.trim().toLowerCase())));
    const currentAlgo = computed(() => ['versions', 'version-diff'].includes(view.value) ? algorithms.value.find(a => a.id === route.value.id) : visibleAlgorithms.value.find(a => a.id === algorithmId.value) || visibleAlgorithms.value[0]);
    const currentVersion = computed(() => currentAlgo.value?.versions.find(v => v.id === versionSelection.value) || currentAlgo.value?.versions.at(-1));
    const runningFirst = computed(() => [...queues.value.filter(job => job.state === '运行中'), ...queues.value.filter(job => job.state === '排队中'), ...runs.value]);
    const filteredRuns = computed(() => runningFirst.value.filter(run => jobMatchesGroup(run)));
    const displayHost = run => runMachine(run) || (run.state === '排队中' ? run.server : null);
    const runHosts = computed(() => [...new Set(filteredRuns.value.map(displayHost).filter(Boolean))].sort());
    const visibleRuns = computed(() => filteredRuns.value.filter(run => (!runStatus.value || run.state === runStatus.value) && (!runHost.value || displayHost(run) === runHost.value)));
    const currentRun = computed(() => runningFirst.value.find(run => run.id === route.value.id));
    const currentDataset = computed(() => datasets.value.find(item => item.id === route.value.id));
    const currentDatasetTree = computed(() => {
      try { return datasetTree(currentDataset.value?.tree || ''); } catch { return null; }
    });
    const currentReport = computed(() => seed.reports.find(item => item.path === route.value.id));
    const runReports = computed(() => seed.reports.filter(item => item.runs.includes(currentRun.value?.id)));
    const visibleReports = computed(() => seed.reports.filter(r => matchesGroup(r.tags)));
    const comparable = run => Object.keys(run.metrics || {}).length > 0;
    const comparedRuns = computed(() => (view.value === 'comparison' ? (route.value.id || '').split(',') : comparison.value).map(id => runs.value.find(r => r.id === id)).filter(run => run && comparable(run)));
    const metrics = computed(() => [...new Set(comparedRuns.value.flatMap(run => Object.keys(run.metrics)))]);
    const chartMetrics = computed(() => metrics.value.filter(key => comparedRuns.value.some(run => typeof run.metrics[key] === 'number')));
    const comparableRuns = computed(() => visibleRuns.value.filter(comparable));
    const allRunsSelected = computed(() => comparableRuns.value.length > 0 && comparableRuns.value.every(run => comparison.value.includes(run.id)));
    const workspaceRows = computed(() => workspaces.value.map(item => ({ ...item, algorithmCount: algorithms.value.filter(asset => matchesTags(asset.tags, item.tags)).length, datasetCount: datasets.value.filter(asset => matchesTags(asset.tags, item.tags)).length })));
    const formatMetric = value => value == null ? '—' : typeof value === 'number' ? value.toLocaleString('en-US', { maximumFractionDigits: 4 }) : String(value);
    const chartWidth = run => {
      const value = row => typeof row.metrics[chartMetric.value] === 'number' ? row.metrics[chartMetric.value] : 0;
      const max = Math.max(0, ...comparedRuns.value.map(value));
      return max ? Math.max(0, value(run) / max * 100) : 0;
    };

    const persistedState = {
      algorithms, datasets, servers, pending, dismissedDrafts, queues, runs, workspaces, group,
      deviceBenchmarks, pairBenchmarks, probeInterval, nextRun, mode
    };
    watch(Object.values(persistedState), () => {
      try {
        const snapshot = Object.fromEntries(Object.entries(persistedState).map(([key, state]) => [key, unref(state)]));
        localStorage.setItem(storageKey, JSON.stringify({ hardwareLayout: 1, ...snapshot }));
      } catch (error) { if (error.name === 'QuotaExceededError') folderError.value = '浏览器存储空间不足，最新改动只保留在当前页面。'; }
    }, { deep: true });
    watch(selected, () => { reviewNotice.value = ''; });
    watch(currentAlgo, item => { if (item) versionSelection.value = [...item.versions].reverse().find(v => !v.auto)?.id || item.versions.at(-1)?.id; }, { immediate: true });
    watch(group, () => { runHost.value = ''; });
    watch([group, runHost, runStatus], () => { comparison.value = []; });
    watch([crossKind, selectedHost], resetPair, { immediate: true });
    watch(route, next => { detailTab.value = next.view === 'dataset' ? 'readme' : 'overview'; csvPage.value = 1; outputFeedback.value = ''; }, { immediate: true });
    watch(chartMetrics, values => { if (!values.includes(chartMetric.value)) chartMetric.value = values[0] || ''; }, { immediate: true });
    function applyRoute(hash) {
      const next = parseRoute(hash);
      if (route.value.view !== next.view || route.value.id !== next.id || route.value.from !== next.from || route.value.to !== next.to || route.value.file !== next.file) { modal.value = null; route.value = next; }
      mobileNav.value = false;
    }
    function onHash() { applyRoute(location.hash); }
    function startProbeTimer() { clearInterval(probeTimer); probeTimer = setInterval(refreshProbeTime, probeInterval.value * 1000); }
    watch(probeInterval, startProbeTimer);
    onMounted(() => {
      window.addEventListener('hashchange', onHash);
      startProbeTimer();
      void scanWorkspace();
      if (location.protocol !== 'file:') workspaceTimer = setInterval(() => void scanWorkspace(), 2_000);
    });
    onUnmounted(() => { window.removeEventListener('hashchange', onHash); clearTimeout(toastTimer); clearTimeout(probeFeedbackTimer); clearTimeout(copyTimer); clearInterval(probeTimer); clearInterval(workspaceTimer); cancelAnimationFrame(paneFrame); });
    function navigate(id) { modal.value = null; applyRoute(id); if (location.hash !== '#'+id) location.hash = id; window.scrollTo(0, 0); }
    function notify(message) { toast.value = message; clearTimeout(toastTimer); toastTimer = setTimeout(() => { toast.value = ''; }, 3500); }
    function selectHost(host) { selectedHostId.value = host.id; focusedNuma.value = null; resourceView.value = 'all'; showProbeDetails.value = false; showDeviceResults.value = true; benchmarkNotice.value = ''; }
    function focusNuma(id) { focusedNuma.value = focusedNuma.value === id ? null : id; }
    function paneLimit() { return Math.max(236, Math.min(480, reviewGrid.value.clientWidth - 440)); }
    function paneWidth() { return reviewGrid.value.querySelector('.inbox-panel').getBoundingClientRect().width; }
    function setPaneTarget(width) {
      paneTarget = Math.min(paneLimit(), Math.max(236, width));
      if (matchMedia('(prefers-reduced-motion: reduce)').matches) { inboxWidth.value = paneTarget; return; }
      if (!paneFrame) { paneTime = performance.now(); paneFrame = requestAnimationFrame(updatePane); }
    }
    function updatePane(now) {
      const elapsed = (now - paneTime) / 1000;
      paneTime = now;
      const offset = inboxWidth.value - paneTarget;
      // A unit-mass spring with stiffness 1200 and damping 80 has roots -20 and -60.
      const slow = (paneVelocity + 60 * offset) / 40 * Math.exp(-20 * elapsed);
      const fast = (offset - (paneVelocity + 60 * offset) / 40) * Math.exp(-60 * elapsed);
      const next = slow + fast;
      if (offset * next <= 0 || Math.abs(next) < .25 || !reviewGrid.value) {
        inboxWidth.value = paneTarget; paneVelocity = 0; paneFrame = 0; return;
      }
      inboxWidth.value = paneTarget + next;
      paneVelocity = -20 * slow - 60 * fast;
      paneFrame = requestAnimationFrame(updatePane);
    }
    function startPaneDrag(event) {
      if (event.button !== 0) return;
      inboxWidth.value = paneWidth();
      paneStart = { x: event.clientX, width: inboxWidth.value };
      resizingInbox.value = true;
      event.currentTarget.setPointerCapture(event.pointerId);
    }
    function movePaneDrag(event) { if (paneStart) setPaneTarget(paneStart.width + event.clientX - paneStart.x); }
    function finishPaneDrag() { paneStart = null; resizingInbox.value = false; }
    function resizePaneWithKey(event) {
      const steps = { ArrowLeft: -24, ArrowRight: 24, Home: -Infinity, End: Infinity };
      if (!Object.hasOwn(steps, event.key)) return;
      event.preventDefault();
      inboxWidth.value = paneWidth();
      setPaneTarget(inboxWidth.value + steps[event.key]);
    }
    function selectInbox(item) { selectedId.value = item.id; }
    function chooseAlgorithm(item) { algorithmId.value = item.id; }
    async function locateVersion(id) {
      versionSelection.value = id;
      await nextTick();
      document.querySelector('.dag-node.node-selected')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }
    function selectAllRuns(event) {
      const ids = comparableRuns.value.map(run => run.id);
      comparison.value = event.target.checked ? [...new Set([...comparison.value, ...ids])] : comparison.value.filter(id => !ids.includes(id));
    }
    function openComparison(ids = comparison.value) { navigate(`runs/compare/${encodeURIComponent(ids.join(','))}`); }
    function open(kind, item) { modal.value = { kind, item }; }
    function closeModal() { modal.value = null; }
    const dialogTitle = computed(() => {
      const { kind, item } = modal.value || {};
      return { reject: '退回草稿', mode: '运行模式控制', task: item ? '核对并提交任务 JSON' : '新建任务 · JSON', serverConfig: '新增服务器', probeConfig: '探测频率', cancelRun: item?.state === '运行中' ? '确认取消运行' : '确认取消排队', workspace: item ? '编辑研究组' : '新建研究组', program: '程序配置', prepare: '准备版本文件夹', datasetEdit: item ? '编辑数据集' : '登记数据集', protocol: '工作区协议' }[kind];
    });
    async function copy(value) {
      try {
        await navigator.clipboard.writeText(value);
        copiedPath.value = value;
        clearTimeout(copyTimer);
        copyTimer = setTimeout(() => { copiedPath.value = ''; }, 2500);
      } catch { window.prompt('复制草稿路径', value); }
    }


    const reviewAlgorithm = computed(() => selected.value?.type === 'version' ? algorithms.value.find(item => item.id === selected.value.algo) : null);
    const reviewVersions = computed(() => (reviewAlgorithm.value?.versions || []).filter(version => !selected.value?.workspace || version.workspace));
    const reviewParent = computed(() => reviewVersions.value.find(item => item.id === selected.value?.parent));
    const reviewBaseRecord = computed(() => diskRecord(reviewAlgorithm.value, reviewParent.value));
    const reviewBase = computed(() => reviewParent.value ? snapshotFor(reviewAlgorithm.value, reviewParent.value) : null);
    const reviewSnapshot = computed(() => !reviewAlgorithm.value ? null : selected.value.workspace ? selected.value.snapshot : draftSnapshot(reviewAlgorithm.value, selected.value));
    const reviewFiles = computed(() => reviewBase.value && reviewSnapshot.value ? diffFiles(reviewBase.value, reviewSnapshot.value) : []);
    const reviewTotals = computed(() => diffTotals(reviewFiles.value));
    const reviewDiffFile = computed(() => route.value.file);
    const waitingForDraft = computed(() => route.value.id?.startsWith('folder:') && location.protocol !== 'file:' && !workspaceOnline.value && !folderError.value);
    const reviewDiffMessage = computed(() => selected.value?.loadError || reviewBaseRecord.value?.error ||
      (!reviewParent.value ? '选择前驱版本后查看代码变更。' : !reviewBase.value || !reviewSnapshot.value ? '正在读取代码…' : '与此前驱相比没有文件变更。'));
    const versionNumberError = computed(() => {
      const id = selected.value?.version?.trim();
      if (selected.value?.type !== 'version' || !id) return '';
      if (!versionIdPattern.test(id) || id.endsWith('.')) return '请输入有效版本号，例如 v0.4.2。';
      if (reviewAlgorithm.value?.versions.some(item => item.id.toLowerCase() === id.toLowerCase())) return '该版本号已存在。';
      return '';
    });
    const readyToSubmit = computed(() => Boolean(reviewParent.value && reviewFiles.value.length && selected.value?.version?.trim() && !versionNumberError.value && !submittingVersion.value));
    watch([route, selected, reviewVersions], ([next, draft, versions]) => {
      if (next.view === 'draft-diff' && draft && next.from && draft.parent !== next.from && versions.some(version => version.id === next.from)) changeParent(draft, next.from);
    }, { immediate: true });
    watch(() => selected.value?.workspace ? selected.value.id + '@' + selected.value.revision : '', () => void loadDraft(selected.value), { immediate: true });
    watch([reviewAlgorithm, reviewParent], ([algorithm, version]) => void loadDiskVersion(algorithm, version), { immediate: true });

    const compareBase = computed(() => view.value === 'version-diff' ? currentAlgo.value?.versions.find(item => item.id === route.value.from) : undefined);
    const compareHead = computed(() => view.value === 'version-diff' ? currentAlgo.value?.versions.find(item => item.id === route.value.to) : undefined);
    const compareBaseSnapshot = computed(() => currentAlgo.value ? snapshotFor(currentAlgo.value, compareBase.value) : null);
    const compareHeadSnapshot = computed(() => currentAlgo.value && compareHead.value ? snapshotFor(currentAlgo.value, compareHead.value) : null);
    const compareSourcesError = computed(() => diskRecord(currentAlgo.value, compareBase.value)?.error || diskRecord(currentAlgo.value, compareHead.value)?.error);
    const comparisonLoading = computed(() => compareHead.value && (!compareHeadSnapshot.value || (compareBase.value && !compareBaseSnapshot.value)));
    const compareFiles = computed(() => {
      if (!compareHead.value || (route.value.from && !compareBase.value) || compareBase.value?.id === compareHead.value.id) return [];
      if (!compareBaseSnapshot.value || !compareHeadSnapshot.value) return [];
      return diffFiles(compareBaseSnapshot.value, compareHeadSnapshot.value);
    });
    watch([currentAlgo, compareBase, compareHead], ([algorithm, base, head]) => {
      void loadDiskVersion(algorithm, base);
      void loadDiskVersion(algorithm, head);
    }, { immediate: true });
    const compareTotals = computed(() => diffTotals(compareFiles.value));

    function draftDiffPath(draft, file) {
      const query = new URLSearchParams();
      if (draft.parent) query.set('base', draft.parent);
      if (file) query.set('file', file);
      return 'inbox/' + encodeURIComponent(draft.id) + '/diff' + (query.size ? '?' + query : '');
    }
    function openDraftDiff(draft, file) {
      selectInbox(draft);
      navigate(draftDiffPath(draft, file));
    }
    function changeDraftDiffParent(parent) {
      changeParent(selected.value, parent);
      navigate(draftDiffPath(selected.value, route.value.file));
    }
    function returnToDraft() {
      const draft = selected.value;
      if (draft) {
        if (!jobMatchesGroup(draft)) group.value = '';
        if (inboxFilter.value === 'task') inboxFilter.value = 'version';
        selectInbox(draft);
      }
      navigate('inbox');
    }

    function comparisonPath(algorithm, from, to) {
      const query = new URLSearchParams({ base: from || '', head: to || '' });
      return 'algorithms/' + encodeURIComponent(algorithm.id) + '/diff?' + query;
    }
    function openVersionCompare(version = currentVersion.value) {
      navigate(comparisonPath(currentAlgo.value, version.parent, version.id));
    }
    function changeComparison(side, id) {
      navigate(comparisonPath(currentAlgo.value, side === 'base' ? id : route.value.from, side === 'head' ? id : route.value.to));
    }

    function versionKey(algorithm, version) { return algorithm.id + '/' + version.id; }
    function diskRecord(algorithm, version) {
      return version?.workspace ? versionFiles.get(versionKey(algorithm, version)) : null;
    }
    function snapshotFor(algorithm, version) {
      return version?.workspace ? diskRecord(algorithm, version)?.snapshot : versionSnapshot(algorithm, version);
    }
    async function loadDiskVersion(algorithm, version) {
      if (!version?.workspace) return;
      const key = versionKey(algorithm, version);
      if (versionFiles.has(key)) return;
      const state = reactive({ snapshot: null, revision: '', error: '' });
      versionFiles.set(key, state);
      try {
        const result = await workspaceRequest('version', { query: { algo: algorithm.id, version: version.id } });
        Object.assign(state, result);
      } catch (error) { state.error = error.message; }
    }

    async function loadDraft(draft) {
      if (!draft?.workspace || draft.loadedRevision === draft.revision || draft.loadingRevision === draft.revision) return;
      const revision = draft.revision;
      draft.loadingRevision = revision;
      draft.loadError = '';
      try {
        const result = await workspaceRequest('draft', { query: { algo: draft.algo, folder: draft.folder, revision } });
        if (draft.revision === revision) {
          draft.snapshot = result.snapshot;
          draft.loadedRevision = result.revision;
        }
      } catch (error) {
        if (draft.revision === revision) draft.loadError = error.message;
      } finally {
        if (draft.loadingRevision === revision) draft.loadingRevision = '';
      }
    }

    function changeParent(draft, value) {
      draft.parent = value;
      reviewNotice.value = '';
    }
    function updateDraftVersion(draft, value) {
      draft.version = value;
      reviewNotice.value = '';
    }
    function updateDraftMessage(draft, value) {
      draft.summary = value;
      draft.manualMessage = true;
      reviewNotice.value = '';
    }
    function openPrepareVersion() {
      open('prepare', { algorithm: currentAlgo.value, parent: currentVersion.value });
    }

    function applyWorkspace(data) {
      if (!Array.isArray(data.drafts) || !Array.isArray(data.versions)) throw Error('本地工作区返回了无效索引。');
      for (const algorithm of algorithms.value) {
        const disk = data.versions.filter(version => version.algo === algorithm.id);
        const seen = new Set(disk.map(version => version.id));
        const versions = [...disk, ...algorithm.versions.filter(version => !version.workspace && !seen.has(version.id))];
        if (JSON.stringify(versions) !== JSON.stringify(algorithm.versions)) algorithm.versions = versions;
      }
      const previous = new Map(liveDrafts.value.map(draft => [draft.id, draft]));
      liveDrafts.value = data.drafts.map(incoming => {
        const id = 'folder:' + incoming.algo + '/' + incoming.folder;
        const old = previous.get(id);
        if (old?.revision === incoming.revision) return old;
        const algorithm = algorithms.value.find(item => item.id === incoming.algo);
        const when = new Date(incoming.changedAt).toLocaleString('zh-CN', { ...timeFormat, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
        const info = { ...incoming, when, id, type: 'version', workspace: true, title: incoming.folder, tags: algorithm?.tags || [],
          snapshot: null, loadedRevision: '', loadError: '' };
        if (old) { Object.assign(old, info, { summary: old.manualMessage ? old.summary : incoming.summary }); return old; }
        return { ...info, parent: '', version: '' };
      });
      workspaceOnline.value = true;
      folderStatus.value = 'exp_workspace/ · 自动扫描 · ' + new Date(data.scannedAt).toLocaleTimeString('zh-CN', timeFormat);
    }

    async function scanWorkspace(manual = false) {
      if (location.protocol === 'file:') { folderStatus.value = '离线演示 · 本地服务启动后可自动扫描工作区'; return; }
      if (manual) scanningFolder.value = true;
      if (activeScan) {
        if (!manual) return activeScan;
        await activeScan;
      }
      activeScan = (async () => {
        try {
          const data = await workspaceRequest(manual ? 'refresh' : '', manual ? { body: {} } : {});
          applyWorkspace(data);
          folderError.value = '';
          if (manual && selected.value?.workspace) {
            const base = diskRecord(reviewAlgorithm.value, reviewParent.value);
            if (base?.error) {
              versionFiles.delete(versionKey(reviewAlgorithm.value, reviewParent.value));
              void loadDiskVersion(reviewAlgorithm.value, reviewParent.value);
            }
            void loadDraft(selected.value);
          }
        } catch {
          folderError.value = '工作区服务暂不可用。启动本地服务后可刷新收件箱。';
        } finally { activeScan = null; if (manual) scanningFolder.value = false; }
      })();
      return activeScan;
    }

    function freezeDraft(item, auto = false) {
      const algorithm = algorithms.value.find(entry => entry.id === item.algo);
      const message = item.summary?.trim() || item.title;
      algorithm.versions.push({
        id: item.version, parent: item.parent, date: dateStamp().slice(0, 5).replace('-', '/'), note: message.split('\n')[0],
        message, snapshot: clone(draftSnapshot(algorithm, item, auto)), draft: item.id, auto
      });
    }
    function rejectDraft(item) {
      if (item.workspace) dismissedDrafts.value[item.id] = item.revision;
      else pending.value = pending.value.filter(row => row.id !== item.id);
      closeModal();
      notify('草稿已退回');
    }
    async function submitVersion(item) {
      if (item.id !== selected.value?.id || !readyToSubmit.value) return;
      const version = item.version.trim(), parent = item.parent;
      const algorithm = reviewAlgorithm.value;
      const parentRevision = reviewBaseRecord.value?.revision;
      submittingVersion.value = true;
      reviewNotice.value = '';
      try {
        if (item.workspace) {
          const response = await workspaceRequest('archive', { body: { algo: item.algo, folder: item.folder, revision: item.loadedRevision,
            parent, version, parentRevision, message: item.summary || '' } });
          if (activeScan) await activeScan;
          applyWorkspace(response.workspace);
          submittedVersion.value = { path: response.result.path || 'algos/' + item.algo + '/versions/' + version + '/',
            compare: comparisonPath(algorithm, parent, version), version };
        } else {
          freezeDraft({ ...item, version });
          pending.value = pending.value.filter(row => row.id !== item.id);
        }
        algorithmId.value = item.algo;
        versionSelection.value = version;
        if (!item.workspace) notify(version + ' 已保存到离线演示');
      } catch (error) {
        if (error.status === 409) {
          versionFiles.delete(versionKey(algorithm, { id: parent }));
          await scanWorkspace(true);
          void loadDiskVersion(algorithm, algorithm.versions.find(candidate => candidate.id === parent));
        }
        if (selected.value?.id === item.id) reviewNotice.value = error.message;
        else notify(error.message);
      } finally { submittingVersion.value = false; }
    }

    function toPayload(item, parameters = item.config) {
      const resources = { server: item.server, gpu_count: item.gpu, numa_count: requestedNumaCount(item) };
      if (item.requestedNumaIds) resources.numa_ids = item.requestedNumaIds;
      const payload = config => ({ algorithm_id: item.algo, version_id: item.version, dataset_name: datasetName(item.dataset), resources, config });
      return Array.isArray(parameters) ? parameters.map(payload) : payload(parameters);
    }
    function taskExample() {
      const algorithm = algorithms.value.find(item => item.versions.length && matchesGroup(item.tags));
      const candidates = datasets.value.filter(item => matchesGroup(item.tags));
      const dataset = candidates.find(item => servers.value.some(host => host.ready && Object.hasOwn(item.paths, host.id))) || candidates[0];
      const host = servers.value.find(item => item.ready && dataset && Object.hasOwn(dataset.paths, item.id));
      const version = algorithm?.versions.findLast(item => !item.auto) || algorithm?.versions.at(-1);
      return toPayload({ algo: algorithm?.id || '', version: version?.id || '', dataset: dataset?.id || '', server: host?.id || '', gpu: 0, numaCount: Math.min(2, host?.numa.length || 0), config: {} });
    }
    function openTask(item) {
      taskJson.value = pretty(item ? toPayload(item) : taskExample());
      taskFeedback.value = '';
      taskValid.value = false;
      open('task', item);
    }
    function formatTaskJson() {
      try { taskJson.value = pretty(JSON.parse(taskJson.value)); taskFeedback.value = ''; }
      catch { taskValid.value = false; taskFeedback.value = 'JSON 语法无效，请检查引号、括号和逗号。'; }
    }
    const jobKeys = ['algorithm_id', 'version_id', 'dataset_name', 'resources', 'config'];
    function checkJob(job) {
      if (!isObject(job) || Object.keys(job).length !== jobKeys.length || !jobKeys.every(key => Object.hasOwn(job, key))) throw Error('必填字段为 algorithm_id、version_id、dataset_name、resources 和 config，且不可包含额外字段。');
      if (!isObject(job.config)) throw Error('config 必须是 JSON 对象。');
      const algorithm = algorithms.value.find(a => a.id === job.algorithm_id);
      if (!algorithm?.versions.some(v => v.id === job.version_id)) throw Error('请选择已冻结的有效算法版本。');
      if (typeof job.dataset_name !== 'string' || !job.dataset_name.trim()) throw Error('每次运行只能指定一个数据集。dataset_name 必须是单个名称字符串。');
      const dataset = datasets.value.find(d => d.name === job.dataset_name);
      if (!dataset) throw Error('dataset_name 必须与已登记数据集名称一致。');
      if (!isObject(job.resources)) throw Error('resources 必须是 JSON 对象。');
      const host = servers.value.find(item => item.id === job.resources.server && item.ready);
      if (!host) throw Error('resources.server 必须是在线服务器的别名。');
      if (!Object.hasOwn(dataset.paths, host.id)) throw Error('数据集 ' + dataset.name + ' 尚未在 ' + host.id + ' 上配置路径。');
      return { algo: job.algorithm_id, version: job.version_id, dataset: dataset.id, ...readResources(job.resources, host), config: job.config };
    }

    function validateTask() {
      try {
        const payload = JSON.parse(taskJson.value);
        const list = Array.isArray(payload) ? payload : [payload];
        if (!list.length) throw Error('批量任务必须至少包含一组。');
        const jobs = list.map((entry, index) => {
          try { return checkJob(entry); } catch (error) { throw Error(`${list.length > 1 ? `第 ${index + 1} 组：` : ''}${error.message}`); }
        });
        taskValid.value = true; taskFeedback.value = `校验通过，可以提交 ${jobs.length} 个任务。`;
        return jobs;
      } catch (error) { taskValid.value = false; taskFeedback.value = error instanceof SyntaxError ? 'JSON 语法无效，请检查引号、括号和逗号。' : error.message; return null; }
    }
    function enqueue(job) {
      const count = requestedNumaCount(job);
      const numa = job.requestedNumaIds?.length ? 'NUMA ' + job.requestedNumaIds.join(', ') : count ? count + ' 个空闲 NUMA 节点' : '';
      const resources = [numa, job.gpu ? `${job.gpu} 块 GPU` : ''].filter(Boolean);
      const id = `RUN-${nextRun.value++}`;
      queues.value.push({ ...job, datasetLabel: datasetName(job.dataset), id, outputPath: outputPath({ id }), state: '排队中', binding: `等待${resources.length ? ' '+resources.join(' 和 ') : '调度'}` });
    }
    function submitTask() {
      const jobs = validateTask();
      if (!jobs) return;
      const draft = modal.value.item;
      jobs.forEach(enqueue);
      if (draft) pending.value = pending.value.filter(item => item.id !== draft.id);
      closeModal();
      if (jobs.some(job => !jobMatchesGroup(job))) group.value = '';
      runStatus.value = ''; runHost.value = '';
      navigate('runs');
      notify(`已提交 ${jobs.length} 个任务到队列`);
    }

    const modeServers = computed(() => servers.value.filter(server => server.ready).map(server => {
      const allowed = modeForm.value.allowed.includes(server.id);
      const resources = [
        { kind: 'numa', label: 'NUMA', prefix: 'n' },
        { kind: 'gpu', label: 'GPU', prefix: 'g' }
      ].map(({ kind, label, prefix }) => {
        const keys = server[kind].map((_, index) => `${server.id}/${prefix}${index}`);
        const count = allowed ? keys.filter(key => modeForm.value[kind].includes(key)).length : 0;
        return { kind, label, keys, all: count > 0 && count === keys.length, partial: count > 0 && count < keys.length };
      });
      return { id: server.id, allowed, resources };
    }));
    function toggleModeResources(serverId, resource, checked) {
      if (mode.active || !resource.keys.length) return;
      const config = modeForm.value;
      if (checked && !config.allowed.includes(serverId)) config.allowed.push(serverId);
      const otherServers = config[resource.kind].filter(key => !key.startsWith(serverId + '/'));
      config[resource.kind] = checked ? [...otherServers, ...resource.keys] : otherServers;
    }
    function openMode() { modeForm.value = clone(mode); modeError.value = ''; autoScenario.value = 'normal'; open('mode'); }
    function saveMode() {
      const data = modeForm.value;
      if (!Number.isInteger(data.limit) || data.limit < 1 || !Number.isInteger(data.timeout) || data.timeout < 1) { modeError.value = '提交上限和超时上限都必须为正整数。'; return; }
      if (!data.allowed.length || data.allowed.some(id => !data.numa.some(n => n.startsWith(id+'/')) && !data.gpu.some(g => g.startsWith(id+'/')))) { modeError.value = '请至少允许一台服务器，并为每台允许的服务器明确选择 NUMA 或 GPU。'; return; }
      Object.assign(mode, { ...data, numa: data.numa.filter(key => data.allowed.includes(key.split('/')[0])), gpu: data.gpu.filter(key => data.allowed.includes(key.split('/')[0])), active: true, submitted: 0, last: '' });
      closeModal(); notify('自主探索模式已开启');
    }
    function endMode(message) { mode.active = false; mode.last = message; closeModal(); navigate('inbox'); notify(message); }
    function simulateAuto() {
      if (autoScenario.value === 'blocked') { endMode('任务请求白名单之外的资源，已切回审阅模式。'); return; }
      const server = servers.value.find(s => mode.allowed.includes(s.id) && s.ready);
      if (!server) { endMode('白名单服务器不可用，已切回审阅模式。'); return; }
      const numaAllow = mode.numa.filter(x => x.startsWith(server.id+'/')).map(x => Number(x.split('/n')[1]));
      const gpuAllow = mode.gpu.filter(x => x.startsWith(server.id+'/')).map(x => Number(x.split('/g')[1]));
      const parent = algorithms.value[0].versions.filter(v => !v.auto).at(-1);
      const version = `${parent.id}-auto.${nextRun.value}`;
      const dataset = datasets.value.find(d => Object.hasOwn(d.paths, server.id));
      if (!dataset || (!numaAllow.length && !gpuAllow.length)) { endMode('任务资源超出白名单，已切回审阅模式。'); return; }
      const job = { algo: algorithms.value[0].id, version, dataset: dataset.id, server: server.id, gpu: gpuAllow.length ? 1 : 0, numaCount: numaAllow.length ? 1 : 0, config: { ef_search: 96, top_k: 10 }, auto: true, timeout: mode.timeout, numaAllow, gpuAllow };
      freezeDraft({ id: 'auto-' + nextRun.value, algo: job.algo, version, parent: parent.id, title: '自主探索参数扫描' }, true);
      try { checkJob(toPayload(job, job.config)); } catch (error) { algorithms.value[0].versions.pop(); modeError.value = error.message; return; }
      enqueue(job); mode.submitted++;
      if (autoScenario.value === 'timeout') {
        const queued = queues.value.at(-1);
        queued.executedOn = server.id;
        queued.numaIds = numaAllow.slice(0, job.numaCount);
        queued.gpuIds = gpuAllow.slice(0, job.gpu);
        queued.binding = bindingLabel(queued.numaIds, queued.gpuIds);
        finishJob(queued, '失败', '[runner] 超过自主探索单任务超时上限');
        endMode('模拟任务已达到单任务超时上限，系统切回审阅模式。');
      } else if (mode.submitted >= mode.limit) endMode('已达到最大自动提交次数，系统切回审阅模式。');
      else notify(`${version} 已自动冻结并进入队列`);
    }

    function refreshProbeTime() { probeTime.value = '最近探测 ' + timestamp(); }
    function probe() {
      if (probing.value) return;
      probing.value = true;
      probeFeedbackTimer = setTimeout(() => { refreshProbeTime(); probing.value = false; }, 560);
    }
    function openServer() { serverForm.value = { alias: '' }; serverError.value = ''; open('serverConfig'); }
    function openProbeConfig() { serverForm.value = { interval: probeInterval.value }; serverError.value = ''; open('probeConfig'); }
    function saveProbeConfig() {
      const { interval } = serverForm.value;
      if (!Number.isInteger(interval) || interval < 5) { serverError.value = '探测周期需为至少 5 秒的整数。'; return; }
      probeInterval.value = interval;
      closeModal(); notify('探测频率已保存');
    }
    function saveServer() {
      const { alias } = serverForm.value;
      if (!/^[\w.-]+$/.test(alias) || servers.value.some(s => s.id.toLowerCase() === alias.toLowerCase())) { serverError.value = '请输入有效且尚未登记的 SSH Host 别名。'; return; }
      const host = { id: alias, title: '新增 SSH 节点', ready: false, host: 'ssh '+alias, gpu: [], gpuBusy: [], disk: 0, numa: [], drives: [] };
      servers.value.push(host);
      selectHost(host);
      closeModal(); notify('服务器已添加');
    }
    function benchmarkHost() {
      const host = selectedHost.value;
      if (!host.ready) return;
      const devices = { gpu: host.gpu.map((_, id) => id), numa: host.numa.map((_, id) => id), disk: (host.drives || []).map(item => item.id) };
      const time = dateStamp(), tested = { gpu: 0, numa: 0, disk: 0 }, skipped = [];
      for (const [kind, ids] of Object.entries(devices)) {
        for (const id of ids) {
          if (!benchAvailable(host, kind, id)) { skipped.push(deviceLabel(kind, id)); continue; }
          deviceBenchmarks.value[`${host.id}/${kind}/${id}`] = { ...singleSample(host, kind, id), time };
          tested[kind]++;
        }
      }
      showDeviceResults.value = true;
      benchmarkNotice.value = `模拟测试完成：${tested.numa} 个 NUMA、${tested.gpu} 块 GPU、${tested.disk} 块磁盘。${skipped.length ? `已跳过占用中的 ${skipped.join('、')}。` : ''}`;
    }
    function finishJob(job, state, error) {
      queues.value = queues.value.filter(item => item.id !== job.id);
      const okay = state === '已完成';
      const samples = { 'vector-hnsw': { 'Recall@10': 0.979, QPS: 17960, 'P99 (ms)': 3.85 }, 'query-optimizer': { '查询完成数': 113, 'P99 (ms)': 57.14 }, 'lsm-tuning': { '吞吐 (ops/s)': 28750, '写放大': 3.1 } };
      const run = { ...job, datasetLabel: runDataset(job), executedOn: runMachine(job), state, elapsed: okay ? '04m 26s' : error ? `${job.timeout}m 00s` : '—', date: dateStamp(), metrics: okay ? samples[job.algo] || {} : {}, artifacts: okay ? { stdout: 'stdout.log' } : {}, error };
      if (okay) run.resultCsv = sampleCsv(run);
      runs.value.unshift(run);
      if (job.id === 'RUN-108') {
        const host = servers.value.find(server => server.id === job.server);
        host.gpuBusy[0] = 3;
        if (host.gpuMemory?.[0]) host.gpuMemory[0].used = 1;
        host.numa[0].cpu = 11;
      }
    }
    const canCancel = run => ['排队中', '运行中'].includes(run.state);
    function cancelRun(item) {
      const job = queues.value.find(candidate => candidate.id === item.id && canCancel(candidate));
      if (!job) { closeModal(); return; }
      finishJob(job, '已取消');
      if (['排队中', '运行中'].includes(runStatus.value)) runStatus.value = '';
      if (!runMachine(job) && runHost.value) runHost.value = '';
      closeModal(); notify(`${job.id} 已取消`);
    }
    function simulateQueue() {
      const running = queues.value.filter(job => job.state === '运行中');
      let tripped = false;
      running.forEach(job => {
        const timedOut = job.auto && job.timeout * 60 < 266;
        finishJob(job, timedOut ? '失败' : '已完成', timedOut ? '[runner] 超过自主探索单任务超时上限' : undefined);
        if (timedOut && mode.active) tripped = true;
      });
      if (tripped) { mode.active = false; mode.last = '单任务已达到超时上限，系统切回审阅模式。'; }
      const visited = new Set();
      let launched = 0;
      for (const job of queues.value) {
        if (visited.has(job.server)) continue;
        visited.add(job.server);
        const server = servers.value.find(host => host.id === job.server && host.ready);
        if (!server) continue;
        const count = requestedNumaCount(job);
        const freeNuma = server.numa.flatMap((_, i) => numaFree(server, i) && (!job.numaAllow || job.numaAllow.includes(i)) && (!job.requestedNumaIds || job.requestedNumaIds.includes(i)) ? [i] : []);
        const freeGpu = server.gpu.flatMap((_, i) => gpuFree(server, i) && (!job.gpuAllow || job.gpuAllow.includes(i)) ? [i] : []);
        const numaLabel = job.requestedNumaIds?.length ? 'NUMA ' + job.requestedNumaIds.join(', ') : count + ' 个 NUMA 节点';
        const missing = [freeNuma.length < count ? `${numaLabel}（可用 ${freeNuma.length}）` : '', freeGpu.length < job.gpu ? `${job.gpu} 块 GPU（可用 ${freeGpu.length}）` : ''].filter(Boolean);
        if (missing.length) { job.binding = `等待 ${missing.join(' 和 ')}`; continue; }
        job.state = '运行中';
        job.executedOn = server.id;
        job.gpuIds = freeGpu.slice(0, job.gpu);
        job.numaIds = freeNuma.slice(0, count);
        job.binding = bindingLabel(job.numaIds, job.gpuIds);
        const algorithm = algorithms.value.find(a => a.id === job.algo);
        if (algorithm?.lang === 'C++') {
          const cached = runs.value.some(run => runMachine(run) === job.executedOn && run.algo === job.algo && run.version === job.version && run.state === '已完成');
          job.buildLog = cached ? '[runner] 命中服务器端编译缓存' : `[runner] 首次运行，模拟远程编译\n$ ${algorithm.build}\n[build] 编译完成，已登记缓存产物`;
        }
        launched++;
      }
      notify(tripped ? mode.last : running.length || launched ? `已归档 ${running.length} 项，已启动 ${launched} 项` : '暂无满足空闲阈值的排队任务');
    }
    function openProgram() { program.value = { ...clone(currentAlgo.value), tags: currentAlgo.value.tags.join(', ') }; programError.value = ''; open('program'); }
    function saveProgram() {
      if (!program.value.launch.includes('{config_path}') || !program.value.launch.includes('{output_path}')) { programError.value = '请在启动模板中声明两个路径参数。'; return; }
      const { lang, build, launch } = program.value;
      Object.assign(currentAlgo.value, { lang, build: lang === 'Python' ? '' : build, launch, tags: parseTags(program.value.tags) });
      closeModal(); notify('程序配置已保存');
    }
    function openDatasetEdit(item) {
      datasetForm.value = { name: item?.name || '', type: item?.type || '', size: item?.size || '', desc: item?.desc || '', tree: item?.tree || '', loading: item?.loading || '', tags: (item?.tags || groupTags(group.value)).join('，'), pathsText: pretty(item?.paths || {}) };
      datasetError.value = ''; open('datasetEdit', item);
    }
    function saveDataset() {
      const { pathsText, tags: tagText, ...info } = datasetForm.value;
      const existing = modal.value.item;
      try {
        if (['name', 'type', 'size', 'desc', 'tree', 'loading'].some(key => !info[key])) throw Error('请填写数据集名称、类型、大小、背景、目录和读取流程。');
        datasetTree(info.tree);
        if (datasets.value.some(item => item.id !== existing?.id && item.name.toLowerCase() === info.name.toLowerCase())) throw Error('数据集名称已存在。');
        const paths = JSON.parse(pathsText);
        if (!isObject(paths) || Object.entries(paths).some(([key, value]) => !servers.value.some(server => server.id === key) || typeof value !== 'string' || !value.startsWith('/'))) throw Error('服务器路径需为 JSON 对象，键为服务器别名，值为绝对路径。');
        const data = { ...info, tags: parseTags(tagText), paths };
        if (existing) Object.assign(existing, data);
        else datasets.value.push({ id: 'dataset-' + Date.now(), ...data });
        closeModal(); notify(existing ? '数据集已更新' : '数据集已登记');
      } catch (error) { datasetError.value = error instanceof SyntaxError ? '服务器路径的 JSON 语法无效。' : error.message; }
    }
    function openWorkspace(item) {
      workspaceForm.value = { name: item?.name || '', tags: [...(item?.tags || [])] };
      workspaceError.value = ''; open('workspace', item);
    }
    function saveWorkspace() {
      const { name, tags: selectedTags } = workspaceForm.value;
      const existing = modal.value.item;
      if (!name || !selectedTags.length) { workspaceError.value = '请输入研究组名称，并至少选择一个标签。'; return; }
      if (workspaces.value.some(item => item.id !== existing?.id && item.name.toLowerCase() === name.toLowerCase())) { workspaceError.value = '研究组名称已存在。'; return; }
      if (existing) Object.assign(workspaces.value.find(item => item.id === existing.id), { name, tags: selectedTags });
      else workspaces.value.push({ id: `workspace-${Date.now()}`, name, tags: selectedTags });
      closeModal(); notify(existing ? '研究组已更新' : '研究组已创建，可在顶部选择');
    }
    const runExitCode = run => run.state === '失败' ? (run.auto ? 124 : 2) : run.state === '已完成' ? 0 : null;
    async function refreshRunOutput() {
      const run = currentRun.value;
      if (!run || !workspaceOnline.value || outputReading.value) return;
      outputReading.value = true;
      outputFeedback.value = '';
      try {
        const record = await workspaceRequest('output', { query: { path: outputPath(run) } });
        csvTable(record.resultCsv, record.csvTruncated);
        Object.assign(run, record);
        if (currentRun.value?.id === run.id) { csvPage.value = 1; detailTab.value = 'csv'; }
      } catch (error) {
        if (currentRun.value?.id === run.id) outputFeedback.value = error.message;
      } finally { outputReading.value = false; }
    }
    const currentCsvRaw = computed(() => currentRun.value?.resultCsv ?? (currentRun.value?.state === '已完成' ? sampleCsv(currentRun.value) : ''));
    const runDetailTabs = computed(() => {
      const run = currentRun.value;
      if (!run) return [];
      return [
        { id: 'overview', label: '结果概览', visible: true },
        { id: 'metrics', label: 'metrics.json', visible: run.metrics },
        { id: 'csv', label: 'result.csv', visible: run.state === '已完成' || currentCsvRaw.value },
        { id: 'config', label: 'config.json', visible: run.config },
        { id: 'meta', label: 'run_meta.json', visible: true },
        { id: 'error', label: '错误日志', visible: run.error },
        { id: 'build', label: '编译日志', visible: run.buildLog }
      ].filter(tab => tab.visible);
    });
    const currentCsv = computed(() => {
      try { return { ...csvTable(currentCsvRaw.value, currentRun.value?.csvTruncated), error: '' }; }
      catch (error) { return { headers: [], rows: [], error: error.message }; }
    });
    const csvPages = computed(() => Math.max(1, Math.ceil(currentCsv.value.rows.length / csvPageSize)));
    const csvRows = computed(() => currentCsv.value.rows.slice((csvPage.value - 1) * csvPageSize, csvPage.value * csvPageSize));
    const runDetail = computed(() => {
      const run = currentRun.value;
      if (!run) return '';
      if (detailTab.value === 'error') return run.error;
      if (detailTab.value === 'meta') {
        const server = runMachine(run);
        return pretty({ run_id: run.id, server, target_server: run.server, dataset_id: run.dataset, dataset_name: runDataset(run), output_path: outputPath(run), requested_numa_count: requestedNumaCount(run), ...(run.requestedNumaIds ? { requested_numa_ids: run.requestedNumaIds } : {}), numa_ids: server ? boundIds(run, 'NUMA') : [], gpu_ids: server ? boundIds(run, 'GPU') : [], binding: server ? run.binding : null, elapsed: run.elapsed, exit_code: runExitCode(run), status: run.state });
      }
      if (detailTab.value === 'build') return run.buildLog;
      if (detailTab.value === 'config') return pretty(run.config);
      return pretty(run.metricsDocument || { summary: run.metrics || {}, artifacts: run.artifacts || {} });
    });
    return {
      nav, protocol, page, view, mobileNav, navigate, modal, dialogTitle, open, closeModal, toast, pretty, algoName, datasetName,
      group, tags, workspaces, workspaceRows, workspaceForm, workspaceError, openWorkspace, saveWorkspace,
      inboxItems, overview, inboxFilter, visibleInbox, selected, reviewLayout, reviewDiffFile, reviewFiles, reviewTotals, reviewVersions, reviewParent, reviewDiffMessage, waitingForDraft, draftDiffPath, openDraftDiff, changeDraftDiffParent, returnToDraft, versionNumberError, readyToSubmit, reviewNotice, changeParent, updateDraftVersion, updateDraftMessage, selectInbox, copy, copiedPath, reviewGrid, inboxWidth, resizingInbox, startPaneDrag, movePaneDrag, finishPaneDrag, resizePaneWithKey, rejectDraft, submitVersion, submittingVersion, submittedVersion,
      folderStatus, folderError, workspaceOnline, scanningFolder, scanWorkspace, openPrepareVersion,
      mode, modeForm, modeServers, toggleModeResources, modeError, autoScenario, openMode, saveMode, simulateAuto, endMode,
      toPayload, taskJson, taskFeedback, taskValid, openTask, formatTaskJson, validateTask, submitTask, requestedNumaCount,
      servers, selectedHost, selectHost, resourceView, resourceTabs, focusedNuma, focusNuma, showProbeDetails, ownerOf, numaFree, availableGpu, gpuOnNuma, gpuMemoryPercent, gpuMemoryLabel, cpuThreshold, gpuThreshold, probeInterval, probeTime, probing, probe, openServer, openProbeConfig, serverForm, serverError, saveServer, saveProbeConfig,
      benchmarkHost, benchmarkNotice, hostHasResults, showDeviceResults, benchFormat, deviceLabel, deviceResult, crossKind, crossSource, crossTarget, crossMessage, crossIds, crossAvailable, pairResult, selectedPair, pairValid, selectPair, testPairs,
      algorithmSearch, datasetSearch, visibleAlgorithms, visibleDatasets, chooseAlgorithm, locateVersion, currentAlgo, currentVersion, versionSelection, openVersionCompare, changeComparison, compareBase, compareHead, compareFiles, compareTotals, compareLayout, compareSourcesError, comparisonLoading, fileStatuses, program, programError, openProgram, saveProgram,
      currentDataset, currentDatasetTree, datasetForm, datasetError, openDatasetEdit, saveDataset,
      simulateQueue, canCancel, cancelRun, statusColor, currentRun, visibleRuns, runStatus, runHost, runHosts, runMachine, runDataset, comparable, comparableRuns, comparison, allRunsSelected, selectAllRuns, openComparison, comparedRuns, metrics, chartMetric, chartMetrics, chartColors, chartWidth, formatMetric, detailTab, runDetailTabs, runDetail, runExitCode, outputPath, currentCsvRaw, currentCsv, csvPage, csvPages, csvRows, csvPageSize, refreshRunOutput, outputReading, outputFeedback,
      currentReport, visibleReports, runReports
    };
  } });
  app.use(window.LAB_UI);
  app.use(window.TDesign.default || window.TDesign);
  app.mount('#app');
}());
