<script setup lang="ts">
import { computed } from 'vue';
import MarkdownIt from 'markdown-it';
import { Button as TButton } from 'tdesign-vue-next';
import LabIcon from '@/components/LabIcon.vue';
import { tr, useI18n } from '@/i18n';
import { useLabOpsStore } from '@/stores/labops';
import type { ReportItem } from '@/types/labops';
import type { ParsedRoute } from '@/utils/route';

const props = defineProps<{
  route: ParsedRoute;
}>();

const emit = defineEmits<{
  navigate: [hash: string];
  openCreateReport: [];
  openDeleteReport: [report: ReportItem];
}>();

const store = useLabOpsStore();
const { isEn } = useI18n();

const md = new MarkdownIt({
  html: false,
  linkify: true,
  typographer: false,
});

const defaultImageRule =
  md.renderer.rules.image ||
  ((tokens, idx, options, _env, self) => self.renderToken(tokens, idx, options));

md.renderer.rules.image = (tokens, idx, options, env, self) => {
  const token = tokens[idx];
  const srcIdx = token.attrIndex('src');
  if (srcIdx >= 0 && token.attrs) {
    const rawSrc = token.attrs[srcIdx][1];
    if (rawSrc && !/^(?:https?:|data:|\/)/i.test(rawSrc)) {
      const clean = rawSrc.replace(/^\.?\//, '').replace(/^reports\//, '');
      const envQuery = store.isDemo ? '?env=demo' : '';
      token.attrs[srcIdx][1] = `/api/reports-assets/${clean}${envQuery}`;
    }
  }
  return defaultImageRule(tokens, idx, options, env, self);
};

const visibleReports = computed(() =>
  store.reports.filter((r) => store.matchesGroupTags(r.tags)),
);

const currentReport = computed(() =>
  store.reports.find((r) => r.path === props.route.id),
);

const renderedHtml = computed(() => {
  if (!currentReport.value) return '';
  return md.render(currentReport.value.body || currentReport.value.desc || '');
});

function openComparison(runIds: string[]) {
  emit('navigate', `runs/compare/${encodeURIComponent(runIds.join(','))}`);
}
</script>

<template>
  <section v-if="route.view === 'reports'" :aria-label="tr('报告归档', 'Reports')">
    <div class="section-heading">
      <p class="subtle">
        <template v-if="!isEn">
          外部 AI 写入 <code>reports/*.md</code> 会自动索引入库，也可直接在此撰写归档报告。
        </template>
        <template v-else>
          Markdown files written to <code>reports/*.md</code> by AI agents are indexed automatically, or write a report directly here.
        </template>
      </p>
      <TButton variant="outline" theme="primary" @click="emit('openCreateReport')">
        <template #icon><LabIcon name="plus" /></template>
        {{ tr('撰写报告', 'New Report') }}
      </TButton>
    </div>

    <div v-if="visibleReports.length" class="panel table-wrap">
      <table :aria-label="tr('实验报告', 'Experiment reports')">
        <thead>
          <tr>
            <th>{{ tr('报告', 'Report') }}</th>
            <th>{{ tr('标签', 'Tags') }}</th>
            <th>{{ tr('关联运行', 'Linked Runs') }}</th>
            <th>{{ tr('归档时间', 'Archived At') }}</th>
            <th>{{ tr('操作', 'Actions') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="rep in visibleReports" :key="rep.path">
            <td>
              <strong>{{ rep.name }}</strong>
              <small><code>{{ rep.path }}</code></small>
            </td>
            <td>
              <span class="tag-list">
                <span v-for="tag in rep.tags" :key="tag" class="mini-tag">{{ tag }}</span>
              </span>
            </td>
            <td>{{ rep.runs.length }}</td>
            <td>{{ rep.date }}</td>
            <td>
              <div class="button-row">
                <a
                  class="text-button"
                  :href="`#reports/${encodeURIComponent(rep.path)}`"
                  @click.prevent="emit('navigate', `reports/${encodeURIComponent(rep.path)}`)"
                >{{ tr('阅读报告', 'Read') }}</a>
                <button
                  type="button"
                  class="text-button danger-text"
                  @click="emit('openDeleteReport', rep)"
                >{{ tr('删除', 'Delete') }}</button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else class="panel empty">
      <LabIcon name="file-text" />
      <h2>{{ tr('暂无归档报告', 'No Archived Reports') }}</h2>
      <p>
        <template v-if="!isEn">
          完成实验后可由外部 AI 读取 <code>runs/</code> 生成分析报告至 <code>reports/</code>，或手动撰写归档。
        </template>
        <template v-else>
          After runs finish, an AI agent can analyze <code>runs/</code> and save reports under <code>reports/</code>, or you can write one manually.
        </template>
      </p>
      <TButton variant="outline" theme="primary" @click="emit('openCreateReport')">
        <template #icon><LabIcon name="plus" /></template>
        {{ tr('撰写第一篇报告', 'Write First Report') }}
      </TButton>
    </div>
  </section>

  <section v-else :aria-label="tr('报告详情', 'Report Details')">
    <div class="section-heading">
      <h2>{{ currentReport?.name || tr('找不到此报告', 'Report not found') }}</h2>
      <div class="button-row">
        <a class="text-button" href="#reports" @click.prevent="emit('navigate', 'reports')">
          {{ tr('返回报告归档', 'Back to Reports') }}
        </a>
        <TButton
          v-if="currentReport"
          theme="danger"
          variant="outline"
          size="small"
          @click="emit('openDeleteReport', currentReport)"
        >{{ tr('删除报告', 'Delete Report') }}</TButton>
      </div>
    </div>

    <div v-if="currentReport" class="detail-body panel">
      <p class="subtle"><code>{{ currentReport.path }}</code></p>
      <div class="report-content markdown-body" v-html="renderedHtml" />
      <template v-if="currentReport.runs.length">
        <h3 class="dialog-subhead">{{ tr('关联运行', 'Linked Runs') }}</h3>
        <div class="button-row wrap">
          <a
            v-for="id in currentReport.runs"
            :key="id"
            class="text-button"
            :href="`#runs/${encodeURIComponent(id)}`"
            @click.prevent="emit('navigate', `runs/${encodeURIComponent(id)}`)"
          >{{ id }}</a>
          <TButton
            v-if="currentReport.runs.length > 1"
            variant="outline"
            @click="openComparison(currentReport.runs)"
          >{{ tr('对比结果', 'Compare Results') }}</TButton>
        </div>
      </template>
    </div>
  </section>
</template>
