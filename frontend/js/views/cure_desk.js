const CureDesk = {
  props: ['items'],
  template: `
    <div class="rc-card"><h2>固化房位</h2>
      <table class="rc-table"><thead><tr>
        <th>房位</th><th>区域</th><th>探头</th><th>状态</th><th>在房工单</th><th>工单实称</th>
      </tr></thead>
      <tbody>
        <tr v-for="b in items" :key="b.id">
          <td>{{ b.bay_code }}</td>
          <td>{{ b.zone }}</td>
          <td>{{ b.probe_ok ? '正常' : '断线' }}</td>
          <td>{{ b.status }}</td>
          <td>{{ b.job_code || '—' }}</td>
          <td>
            <span v-if="b.job_code && Number(b.job_weight_verified) === 1" class="rc-badge rc-badge-ok">{{ b.job_pour_weight_g }} g</span>
            <span v-else-if="b.job_code" class="rc-badge rc-badge-warn">空读/未称</span>
            <span v-else>—</span>
          </td>
        </tr>
      </tbody></table>
      <p class="rc-hint">进入固化计时要求正式浇注重量 &gt; 0；RC-251201-01 空读被拒后停在「在浇注」，不会出现在任何固化房位。</p>
    </div>`,
};
