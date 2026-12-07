const JobsDesk = {
  props: ['items'],
  methods: {
    weightText(j) {
      const g = Number(j.pour_weight_g || 0);
      return g > 0 ? `${g} g` : '0 g（空读/未称）';
    },
    sourceBadge(j) {
      if (Number(j.weight_verified) === 1 || j.weight_source === '实称') {
        return { text: '实称', cls: 'rc-badge rc-badge-ok' };
      }
      if (Number(j.pour_weight_g || 0) > 0) {
        return { text: j.weight_source || '有重量', cls: 'rc-badge rc-badge-ok' };
      }
      return { text: '空读未称 · 估算禁入', cls: 'rc-badge rc-badge-warn' };
    },
  },
  template: `
    <div class="rc-card"><h2>浇注工单</h2>
      <table class="rc-table">
        <thead><tr>
          <th>工单号</th><th>模具</th><th>配方</th><th>状态</th>
          <th>正式重量栏</th><th>称重来源</th>
        </tr></thead>
        <tbody>
          <tr v-for="j in items" :key="j.id" :class="{ 'rc-row-empty-scale': sourceBadge(j).cls.includes('warn') }">
            <td>{{ j.job_code }}</td>
            <td>{{ j.mold_code }}</td>
            <td>{{ j.recipe_code }}</td>
            <td>{{ j.status }}</td>
            <td>{{ weightText(j) }}</td>
            <td><span :class="sourceBadge(j).cls">{{ sourceBadge(j).text }}</span></td>
          </tr>
        </tbody>
      </table>
      <p class="rc-hint">正式重量栏只接受地磅真实回传；空读时昨日皮重/估算只许留在影子估算条，不得写入本列。</p>
    </div>`,
};
