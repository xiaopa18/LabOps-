<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue';
import LabIcon from './components/LabIcon.vue';
import LabModals, { type ModalState } from './components/LabModals.vue';
import { useLabOpsStore } from './stores/labops';
import type { ServerItem } from './types/labops';
import { parseHashRoute, type ParsedRoute } from './utils/route';
import AlgorithmsView from './views/AlgorithmsView.vue';
import DatasetsView from './views/DatasetsView.vue';
import InboxView from './views/InboxView.vue';
import ReportsView from './views/ReportsView.vue';
import RunsView from './views/RunsView.vue';
import ServersView from './views/ServersView.vue';
import WorkspacesView from './views/WorkspacesView.vue';

const store = useLabOpsStore();

const NAV_ITEMS = [
  { id: 'inbox' as const, icon: 'inbox', label: '待审阅收件箱' },
  { id: 'workspaces' as const, icon: 'folder', label: '工作区管理' },
  { id: 'servers' as const, icon: 'server', label: '服务器管理' },
  { id: 'algorithms' as const, icon: 'box', label: '算法库' },
  { id: 'datasets' as const, icon: 'database', label: '数据集' },
  { id: 'runs' as const, icon: 'list', label: '实验运行' },
  { id: 'reports' as const, icon: 'file-text', label: '报告归档' },
];

const route = ref<ParsedRoute>(parseHashRoute(window.location.hash));
const mobileNav = ref(false);
const modal = ref<ModalState>(null);
const darkTheme = ref(false);
const serversViewRef = ref<InstanceType<typeof ServersView> | null>(null);

const currentPage = computed(
  () => NAV_ITEMS.find((item) => item.id === route.value.parent) || NAV_ITEMS[0],
);

const filteredInboxCount = computed(
  () => store.inbox.filter((item) => store.jobMatchesGroup(item)).length,
);

function syncHashRoute() {
  const next = parseHashRoute(window.location.hash);
  if (
    route.value.view !== next.view ||
    route.value.id !== next.id ||
    route.value.from !== next.from ||
    route.value.to !== next.to ||
    route.value.file !== next.file
  ) {
    modal.value = null;
    route.value = next;
  }
  mobileNav.value = false;
}

function navigate(hash: string) {
  modal.value = null;
  const clean = hash.replace(/^#/, '');
  if (window.location.hash !== `#${clean}`) {
    window.location.hash = clean;
  } else {
    syncHashRoute();
  }
  window.scrollTo(0, 0);
}

function toggleTheme() {
  darkTheme.value = !darkTheme.value;
  document.documentElement.dataset.theme = darkTheme.value ? 'dark' : 'light';
}

function onServerCreated(server: ServerItem) {
  serversViewRef.value?.selectHost(server);
}

onMounted(async () => {
  window.addEventListener('hashchange', syncHashRoute);
  await store.bootstrap();
  store.connectEvents();
});

onUnmounted(() => {
  window.removeEventListener('hashchange', syncHashRoute);
  store.disconnectEvents();
});
</script>

<template>
  <div class="shell">
    <aside
      id="workspace-navigation"
      class="sidebar"
      :class="{ 'sidebar-open': mobileNav }"
    >
      <a class="brand" href="#inbox" @click.prevent="navigate('inbox')">
        <span class="brand-mark"><LabIcon name="terminal" /></span>
        <span>
          <strong>LabOps</strong>
          <small>科研实验管理</small>
        </span>
      </a>

      <div class="sidebar-main">
        <p class="nav-heading">工作台</p>
        <nav aria-label="工作台">
          <a
            v-for="item in NAV_ITEMS"
            :key="item.id"
            :href="`#${item.id}`"
            class="nav-link"
            :class="{ active: currentPage.id === item.id }"
            :aria-current="currentPage.id === item.id ? 'page' : undefined"
            @click.prevent="navigate(item.id)"
          >
            <LabIcon :name="item.icon" />
            <span>{{ item.label }}</span>
            <b v-if="item.id === 'inbox' && filteredInboxCount" class="nav-count">
              {{ filteredInboxCount }}
            </b>
          </a>
        </nav>
      </div>

      <div class="sidebar-foot">
        <button type="button" class="protocol-link" @click="modal = { kind: 'protocol' }">
          <LabIcon name="book" />
          <span>工作区协议</span>
        </button>
        <div class="workspace">
          <span class="workspace-icon"><LabIcon name="folder" /></span>
          <div>
            <strong>本地工作区</strong>
            <small>exp_workspace/</small>
          </div>
        </div>
      </div>
    </aside>

    <button
      v-if="mobileNav"
      type="button"
      class="mobile-scrim"
      aria-label="关闭导航"
      @click="mobileNav = false"
    />

    <div class="main">
      <header class="topbar">
        <button
          type="button"
          class="icon-button menu-toggle"
          aria-label="打开导航"
          aria-controls="workspace-navigation"
          :aria-expanded="mobileNav"
          @click="mobileNav = !mobileNav"
        >
          <LabIcon name="menu" />
        </button>

        <div class="breadcrumb">
          <LabIcon name="grid" />
          <span>工作台</span>
          <LabIcon name="chevron-right" />
          <strong>{{ currentPage.label }}</strong>
        </div>

        <div class="top-actions">
          <div class="group-filter">
            <LabIcon name="filter" />
            <select
              :value="store.activeGroup"
              aria-label="当前研究组"
              @change="store.selectGroup(($event.target as HTMLSelectElement).value)"
            >
              <option value="">全部研究组</option>
              <option v-for="ws in store.workspaces" :key="ws.id" :value="ws.id">
                {{ ws.name }}
              </option>
            </select>
            <LabIcon name="chevron-down" />
          </div>

          <button
            type="button"
            class="mode-button"
            :class="{ 'mode-auto': store.mode.active }"
            @click="modal = { kind: 'mode' }"
          >
            <LabIcon :name="store.mode.active ? 'bolt' : 'shield'" />
            <span>{{ store.mode.active ? '自主探索模式' : '审阅模式' }}</span>
            <LabIcon name="chevron-down" />
          </button>

          <button
            type="button"
            class="icon-button"
            :title="darkTheme ? '切换为浅色 IDE 主题' : '切换为暗色主题'"
            :aria-label="darkTheme ? '切换为浅色 IDE 主题' : '切换为暗色主题'"
            @click="toggleTheme"
          >
            <LabIcon :name="darkTheme ? 'sun' : 'moon'" />
          </button>
        </div>
      </header>

      <main id="main-content" class="content">
        <h1 class="sr-only">{{ currentPage.label }}</h1>

        <InboxView
          v-if="route.view === 'inbox' || route.view === 'draft-diff'"
          :route="route"
          @navigate="navigate"
          @open-task="modal = { kind: 'task', item: $event }"
          @open-reject="modal = { kind: 'reject', item: $event }"
        />

        <WorkspacesView
          v-else-if="route.view === 'workspaces'"
          @open-workspace="modal = { kind: 'workspace', item: $event }"
        />

        <ServersView
          v-else-if="route.view === 'servers' || route.view === 'benchmarks'"
          ref="serversViewRef"
          :route="route"
          @navigate="navigate"
          @open-add-server="modal = { kind: 'serverConfig' }"
          @open-probe-interval="modal = { kind: 'probeConfig' }"
        />

        <AlgorithmsView
          v-else-if="
            route.view === 'algorithms' ||
            route.view === 'versions' ||
            route.view === 'version-diff'
          "
          :route="route"
          @navigate="navigate"
          @open-program="modal = { kind: 'program', item: $event }"
          @open-prepare="modal = { kind: 'prepare', item: $event }"
        />

        <DatasetsView
          v-else-if="route.view === 'datasets' || route.view === 'dataset'"
          :route="route"
          @navigate="navigate"
          @open-dataset-edit="modal = { kind: 'datasetEdit', item: $event }"
        />

        <RunsView
          v-else-if="
            route.view === 'runs' || route.view === 'run' || route.view === 'comparison'
          "
          :route="route"
          @navigate="navigate"
          @open-new-task="modal = { kind: 'task' }"
          @open-cancel-run="modal = { kind: 'cancelRun', item: $event }"
        />

        <ReportsView
          v-else-if="route.view === 'reports' || route.view === 'report'"
          :route="route"
          @navigate="navigate"
        />

        <footer class="page-foot">
          <span>
            <i />{{ store.ready && !store.connectionError ? '本地工作区已连接' : '正在连接服务' }}
          </span>
          <code>SQLite + exp_workspace/</code>
        </footer>
      </main>
    </div>

    <Transition>
      <div v-if="store.toastMessage" class="toast" role="status">
        <span :key="store.toastMessage" class="toast-check">
          <LabIcon name="check" />
        </span>
        {{ store.toastMessage }}
      </div>
    </Transition>

    <LabModals
      :modal="modal"
      @close="modal = null"
      @navigate="navigate"
      @server-created="onServerCreated"
    />
  </div>
</template>
