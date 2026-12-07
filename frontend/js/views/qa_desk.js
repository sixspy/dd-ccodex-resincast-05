const QaDesk = {
  props: ['items'],
  methods: {
    emptyScale(s) {
      // 硬度页只采硬度；若所属工单没有地磅实称重量，硬度合格也不能替空读背书
      return Number(s.job_weight_verified || 0) !== 1 && Number(s.job_pour_weight_g || 0) <= 0;
    },
  },
  template: `
    <div class="rc-card">
      <h2>硬度质检样</h2>
      <div class="rc-banner-warn">
        硬度枪本枪只采 Shore HB 硬度、不采树脂克数。地磅空读的工单即使硬度回传合格，
        也不得据此放行或进入固化 —— 空读顶替由称重事务闸与固化重量闸拦截。
      </div>
      <table class="rc-table"><thead><tr>
        <th>样号</th><th>工单</th><th>硬度 HB</th><th>结果</th><th>所属工单称重状态</th>
      </tr></thead>
      <tbody>
        <tr v-for="s in items" :key="s.id" :class="{ 'rc-row-empty-scale': emptyScale(s) }">
          <td>{{ s.sample_code }}</td>
          <td>{{ s.job_code }}</td>
          <td>{{ s.shored_hb == null ? '待回传' : s.shored_hb }}</td>
          <td>{{ s.result }}</td>
          <td>
            <span v-if="emptyScale(s)" class="rc-badge rc-badge-warn">
              地磅空读 · 无实称克数{{ s.result === '合格' ? '（硬度合格不得掩盖）' : '' }}
            </span>
            <span v-else class="rc-badge rc-badge-ok">实称 {{ s.job_pour_weight_g }}g · {{ s.job_weight_source || '实称' }}</span>
          </td>
        </tr>
      </tbody></table>
    </div>`,
};
