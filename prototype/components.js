(function () {
  const { computed, ref, reactive, watch, onMounted, onUnmounted } = Vue;
  const { units: benchUnits, format: benchFormat } = window.LAB_BENCHMARKS;

  const icons = {
    grid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
    inbox: '<path d="M5.5 4h13L22 13v5a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-5z"/><path d="M2 13h6l2 3h4l2-3h6"/>',
    server: '<rect x="3" y="4" width="18" height="7" rx="1.5"/><rect x="3" y="13" width="18" height="7" rx="1.5"/><path d="M7 7.5h.01M7 16.5h.01M13 7.5h4M13 16.5h4"/>',
    box: '<path d="m12 3 9 5v8l-9 5-9-5V8l9-5zM3 8l9 5 9-5M12 13v8"/>',
    book: '<path d="M3 5a2 2 0 0 1 2-2h14v18H5a2 2 0 0 1-2-2V5zM3 18a2 2 0 0 1 2-2h14M8 7h7M8 10h5"/>',
    folder: '<path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    external: '<path d="M13 5h6v6m0-6-9 9m7-1v5a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1h5"/>',
    'chevron-right': '<path d="m9 6 6 6-6 6"/>', 'chevron-down': '<path d="m6 9 6 6 6-6"/>',
    filter: '<path d="M4 6h16M7 12h10m-7 6h4"/>', shield: '<path d="M12 22s7-3.6 7-10V5l-7-3-7 3v7c0 6.4 7 10 7 10z"/><path d="m9 12 2 2 4-4"/>',
    branch: '<circle cx="6" cy="5" r="2.4"/><circle cx="6" cy="19" r="2.4"/><circle cx="18" cy="6" r="2.4"/><path d="M6 7.5v9m12-8c0 5-5 7-12 7"/>',
    file: '<path d="M13.5 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9.5zM13 3v7h7"/>',
    'file-text': '<path d="M13.5 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9.5zM13 3v7h7M8 14h8m-8 3h6"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
    code: '<path d="m8 7-5 5 5 5m8-10 5 5-5 5m-2-13-4 16"/>',
    lock: '<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3m-4 4v3"/>',
    terminal: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m7 9 3 3-3 3m6 0h4"/>',
    check: '<path d="m5 12 4 4L19 6"/>', plus: '<path d="M12 5v14M5 12h14"/>',
    database: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    close: '<path d="m6 6 12 12M18 6 6 18"/>', menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
    bolt: '<path d="M13 2 4 14h7l-1 8 10-12h-7l1-8z"/>', zap: '<path d="M13 2 4 14h7l-1 8 10-12h-7l1-8z"/>',
    list: '<path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"/>',
    edit: '<path d="m14 5 5 5M5 15 16 4a2 2 0 0 1 3 0l1 1a2 2 0 0 1 0 3L9 19l-5 1z"/>',
    play: '<path d="m7 4 14 8-14 8z"/>',
    refresh: '<path d="M20 11a8 8 0 1 0-2 6M20 4v7h-7"/>', search: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4 4"/>'
  };
  const LabIcon = { props: ['name'], template: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" v-html="paths"></svg>', computed: { paths() { return icons[this.name] || ''; } } };
  function datasetTree(text) {
    const roots = new Map();
    for (const line of text.split('\n')) {
      const path = line.trim().replace(/\\/g, '/');
      if (!path) continue;
      const parts = path.replace(/\/$/, '').split('/');
      if (parts.some(part => !part || part === '.' || part === '..' || /[:\u0000-\u001f]/.test(part))) throw Error('目录结构需要使用相对路径，请检查空白路径及 “..”。');
      let level = roots;
      parts.forEach((name, index) => {
        const folder = index < parts.length - 1 || path.endsWith('/');
        if (!level.has(name)) level.set(name, { name, folder, children: new Map() });
        const node = level.get(name);
        if (node.folder !== folder) throw Error(name + ' 同时被登记为文件和文件夹，请检查目录结构。');
        level = node.children;
      });
    }
    function nodes(level) {
      return [...level.values()].sort((a, b) => Number(b.folder) - Number(a.folder) || a.name.localeCompare(b.name))
        .map(node => ({ ...node, children: nodes(node.children) }));
    }
    return nodes(roots);
  }
  const datasetTreeView = {
    name: 'DatasetTree', props: { nodes: Array, level: { type: Number, default: 0 } },
    setup(props) {
      const toggled = reactive(new Set());
      const expanded = node => (props.level === 0 && node.children.length > 0) !== toggled.has(node.name);
      function toggle(name) { if (toggled.has(name)) toggled.delete(name); else toggled.add(name); }
      return { expanded, toggle };
    },
    template: `<ul class="dataset-tree" :class="{ 'tree-root': level === 0 }"><li v-for="node in nodes" :key="node.name"><template v-if="node.folder"><button type="button" class="tree-row tree-folder" :aria-expanded="expanded(node)" @click="toggle(node.name)"><lab-icon name="chevron-right" class="tree-chevron"></lab-icon><lab-icon name="folder"></lab-icon><code>{{ node.name }}/</code></button><div class="fold tree-fold" :class="{ 'fold-open': expanded(node) }" :inert="!expanded(node)"><div><dataset-tree v-if="node.children.length" :nodes="node.children" :level="level + 1"></dataset-tree><p v-else class="tree-empty">空文件夹</p></div></div></template><div v-else class="tree-row tree-file"><lab-icon name="file"></lab-icon><code>{{ node.name }}</code></div></li></ul>`
  };
  const labMeter = {
    props: ['name', 'value', 'caption'],
    template: `<div v-if="Number.isFinite(value)" class="meter" :class="{ 'meter-high': value >= 75, 'meter-capacity': caption }"><div role="meter" :aria-label="name" :aria-valuenow="value" aria-valuemin="0" aria-valuemax="100" :aria-valuetext="caption || value+'%'"><i :style="{ width: value+'%' }"></i></div><span>{{ caption || value+'%' }}</span></div><span v-else class="subtle">—</span>`
  };
  const labStream = {
    props: ['text'],
    template: `<span class="stream-text" role="status"><span class="sr-only">{{ text }}</span><span aria-hidden="true" v-for="(character,index) in Array.from(text)" :key="index" :style="{ '--character-index': index }">{{ character }}</span></span>`
  };
  const deviceBenchmark = {
    props: ['kind', 'result'],
    setup() { return { benchFormat, benchUnits }; },
    template: `<dl class="benchmark-stack"><template v-if="kind === 'gpu'"><div v-if="result.fp32 !== undefined"><dt>FP32 算力</dt><dd>{{ benchFormat(result.fp32) }} TFLOPS</dd></div><div v-if="result.fp16 !== undefined"><dt>FP16 Tensor Core 算力</dt><dd>{{ benchFormat(result.fp16) }} TFLOPS</dd></div><div><dt>显存带宽</dt><dd>{{ benchFormat(result.bw) }} GB/s</dd></div></template><template v-else><div><dt>{{ kind === 'disk' ? '顺序读' : '本地内存读' }}</dt><dd>{{ benchFormat(result.read) }} {{ benchUnits[kind] }}</dd></div><div><dt>{{ kind === 'disk' ? '顺序写' : '本地内存写' }}</dt><dd>{{ benchFormat(result.write) }} {{ benchUnits[kind] }}</dd></div></template><div><dt>最近测试</dt><dd>{{ result.time }}</dd></div></dl>`
  };
  const diffView = {
    props: ['rows', 'split'],
    computed: { pairs() {
      const pairs = [];
      let index = 0;
      while (index < this.rows.length) {
        const row = this.rows[index];
        if (row[0] === 'same' || row[0] === 'gap') { pairs.push([row, row]); index++; continue; }
        const left = [], right = [];
        while (index < this.rows.length && !['same', 'gap'].includes(this.rows[index][0])) {
          const change = this.rows[index++];
          (change[0] === 'minus' ? left : right).push(change);
        }
        for (let i = 0; i < Math.max(left.length, right.length); i++) pairs.push([left[i], right[i]]);
      }
      return pairs;
    } },
    template: `<div class="diff-scroll"><table v-if="!split" class="diff-table" aria-label="统一代码差异"><tbody><tr v-for="(row,i) in rows" :key="i" :class="'diff-'+row[0]"><td v-if="row[0] === 'gap'" colspan="4">省略 {{ row[3] }} 行未修改代码</td><template v-else><td>{{ row[1] }}</td><td>{{ row[2] }}</td><td>{{ row[0] === 'plus' ? '+' : row[0] === 'minus' ? '−' : ' ' }}</td><td><code>{{ row[3] }}</code></td></template></tr></tbody></table><div v-else class="split-diff" aria-label="并排代码差异"><template v-for="(pair,i) in pairs" :key="i"><p v-if="pair[0]?.[0] === 'gap'" class="diff-gap">省略 {{ pair[0][3] }} 行未修改代码</p><div v-else class="split-row"><span v-for="(row,j) in pair" :key="j" :class="'diff-'+(row?.[0] || 'empty')"><em>{{ row?.[j+1] }}</em><code>{{ row?.[3] }}</code></span></div></template></div></div>`
  };
  const fileStatuses = { added: '新增', modified: '修改', deleted: '删除', uncompared: '未比较' };
  const fileDiffPanel = {
    props: ['files', 'initialFile', 'layout'], emits: ['update:layout'],
    setup(props) {
      const search = ref(''), path = ref('');
      const filtered = computed(() => {
        const query = search.value.trim().toLowerCase();
        return query ? props.files.filter(file => file.path.toLowerCase().includes(query)) : props.files;
      });
      const active = computed(() => filtered.value.find(file => file.path === path.value) || filtered.value[0]);
      watch(() => props.initialFile, value => { path.value = value || ''; }, { immediate: true });
      return { search, path, filtered, active, fileStatuses };
    },
    template: `<div class="files-compare-layout">
      <section class="panel compare-file-panel" aria-label="变更文件">
        <label class="search-box"><lab-icon name="search"></lab-icon><input v-model="search" placeholder="筛选文件路径" aria-label="筛选变更文件"></label>
        <div class="compare-file-list">
          <button v-for="file in filtered" :key="file.path" class="compare-file-button" :aria-pressed="file.path === active?.path" @click="path = file.path"><span :class="'file-state state-'+file.status">{{ fileStatuses[file.status] }}</span><code :title="file.path">{{ file.path }}</code></button>
          <p v-if="!filtered.length" class="diff-note">没有符合筛选条件的文件。</p>
        </div>
      </section>
      <section v-if="active" class="panel compare-diff-panel" aria-label="所选文件差异">
        <div class="compare-diff-head"><div class="file-heading"><lab-icon name="code"></lab-icon><strong class="mono">{{ active.path }}</strong><span :class="'file-state state-'+active.status">{{ fileStatuses[active.status] }}</span><template v-if="active.added !== undefined"><span class="diff-count plus">+{{ active.added }}</span><span class="diff-count minus">−{{ active.removed }}</span></template></div><div class="segmented small" aria-label="代码差异布局"><button :class="{ chosen: layout === 'unified' }" :aria-pressed="layout === 'unified'" @click="$emit('update:layout', 'unified')">统一</button><button :class="{ chosen: layout === 'split' }" :aria-pressed="layout === 'split'" @click="$emit('update:layout', 'split')">并排</button></div></div>
        <diff-view v-if="active.rows?.length" :rows="active.rows" :split="layout === 'split'"></diff-view><p v-else class="diff-note">{{ active.reason || '空文件。' }}</p>
      </section>
    </div>`
  };
  const versionGraph = {
    props: ['versions', 'active', 'wide'], emits: ['choose'],
    computed: {
      nodes() {
        const layout = new Map(), lanes = new Map(), visiting = new Set();
        const byId = new Map(this.versions.map(version => [version.id, version]));
        const place = v => {
          if (layout.has(v.id)) return layout.get(v.id);
          if (visiting.has(v.id)) return null;
          visiting.add(v.id);
          const parent = byId.has(v.parent) ? place(byId.get(v.parent)) : null;
          const depth = parent ? parent.depth + 1 : 0;
          const lane = lanes.get(depth) || 0;
          lanes.set(depth, lane + 1);
          const node = { ...v, depth, x: 24 + depth * (this.wide ? 182 : 144), y: 20 + lane * (this.wide ? 78 : 64), above: parent };
          layout.set(v.id, node);
          visiting.delete(v.id);
          return node;
        };
        return this.versions.map(place);
      },
      width() { return Math.max(500, ...this.nodes.map(node => node.x + 136)); },
      height() { return Math.max(this.wide ? 315 : 138, ...this.nodes.map(node => node.y + 68)); }
    },
    template: `<div class="dag-scroll"><div class="dag" :style="{ width: width+'px', height: height+'px' }"><svg :width="width" :height="height" aria-hidden="true"><path v-for="n in nodes.filter(n=>n.above)" :key="n.id" :d="'M '+(n.above.x+118)+' '+(n.above.y+23)+' C '+(n.above.x+131)+' '+(n.above.y+23)+', '+(n.x-13)+' '+(n.y+23)+', '+n.x+' '+(n.y+23)" fill="none" stroke="currentColor" stroke-width="1.6"/></svg><button v-for="n in nodes" :key="n.id" class="dag-node" :class="{ 'node-selected': active === n.id, 'node-auto': n.auto }" :style="{ left: n.x+'px', top: n.y+'px' }" :aria-pressed="active === n.id" :title="n.note" @click="$emit('choose', n.id)"><strong><i></i>{{ n.id }}</strong><small>{{ n.auto ? 'auto · ' : '' }}{{ n.date }}</small></button></div></div>`
  };
  const modalFrame = {
    props: ['title', 'wide'], emits: ['close'],
    setup(props, { emit }) {
      const container = ref(null);
      let previous;
      onMounted(() => { previous = document.activeElement; container.value.focus(); document.body.classList.add('modal-open'); });
      onUnmounted(() => { document.body.classList.remove('modal-open'); if (previous?.isConnected) previous.focus(); });
      function keys(event) {
        if (event.key === 'Escape') emit('close');
        if (event.key !== 'Tab') return;
        const controls = Array.from(container.value.querySelectorAll('button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href]'));
        const first = controls[0], last = controls[controls.length - 1];
        if (event.shiftKey && [first, container.value].includes(document.activeElement)) { event.preventDefault(); last?.focus(); }
        if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
      }
      return { container, keys };
    },
    template: '<div class="modal-scrim" @mousedown.self="$emit(\'close\')"><section class="modal-card" :class="{ wide }" ref="container" tabindex="-1" role="dialog" aria-modal="true" aria-labelledby="modal-title" @keydown="keys"><header><h2 id="modal-title">{{ title }}</h2><button class="icon-button" aria-label="关闭弹窗" @click="$emit(\'close\')"><lab-icon name="close"></lab-icon></button></header><div class="modal-body"><slot></slot></div></section></div>'
  };

  const components = {
    'lab-icon': LabIcon,
    'lab-meter': labMeter,
    'lab-stream': labStream,
    'device-benchmark': deviceBenchmark,
    'diff-view': diffView,
    'file-diff-panel': fileDiffPanel,
    'version-graph': versionGraph,
    'modal-frame': modalFrame,
    'dataset-tree': datasetTreeView
  };
  window.LAB_UI = { datasetTree, fileStatuses, install(app) {
    for (const [name, component] of Object.entries(components)) app.component(name, component);
  } };
}());
