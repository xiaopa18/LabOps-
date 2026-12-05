<script setup lang="ts">
import { computed } from 'vue';
import MarkdownIt from 'markdown-it';
import { Button as TButton } from 'tdesign-vue-next';
import { useLabOpsStore } from '@/stores/labops';
import type { ParsedRoute } from '@/utils/route';

const props = defineProps<{
  route: ParsedRoute;
}>();

const emit = defineEmits<{
  navigate: [hash: string];
}>();

const store = useLabOpsStore();

const md = new MarkdownIt({
  html: false,
  linkify: true,
  typographer: false,
});

// 将 reports/ 下的相对图片路径重写到 /api/reports-assets/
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
      token.attrs[srcIdx][1] = `/api/reports-assets/${clean}`;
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
  <section v-if="route.view === 'reports'" aria-label="报告归档">
    <div class="panel table-wrap">
      <table aria-label="实验报告">
        <thead>
          <tr>
            <th>报告</th>
            <th>标签</th>
            <th>关联运行</th>
            <th>归档时间</th>
            <th>操作</th>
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
              <a
                class="text-button"
                :href="`#reports/${encodeURIComponent(rep.path)}`"
                @click.prevent="emit('navigate', `reports/${encodeURIComponent(rep.path)}`)"
              >阅读报告</a>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-if="!visibleReports.length" class="empty">
        <p>当前研究组没有报告。</p>
      </div>
    </div>
  </section>

  <section v-else aria-label="报告详情">
    <div class="section-heading">
      <h2>{{ currentReport?.name || '找不到此报告' }}</h2>
      <a class="text-button" href="#reports" @click.prevent="emit('navigate', 'reports')">
        返回报告归档
      </a>
    </div>

    <div v-if="currentReport" class="detail-body panel">
      <p class="subtle"><code>{{ currentReport.path }}</code></p>
      <div class="report-content markdown-body" v-html="renderedHtml" />
      <template v-if="currentReport.runs.length">
        <h3 class="dialog-subhead">关联运行</h3>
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
          >对比结果</TButton>
        </div>
      </template>
    </div>
  </section>
</template>
