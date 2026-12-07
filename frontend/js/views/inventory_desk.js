const InventoryDesk = {
  props: ['items', 'ledger'],
  template: `
    <div class="rc-card"><h2>树脂料桶库存</h2>
      <table class="rc-table"><thead><tr><th>桶号</th><th>配方</th><th>批次</th><th>余量</th><th>状态</th></tr></thead>
      <tbody>
        <tr v-for="p in items" :key="p.id">
          <td>{{ p.pail_code }}</td>
          <td>{{ p.recipe_code }}</td>
          <td>{{ p.batch_lot }}</td>
          <td>{{ p.remain_kg }} kg</td>
          <td>{{ p.status }}</td>
        </tr>
      </tbody></table>
      <p class="rc-hint">空读时余量不得减：任何估算/昨日皮重都不触发扣减。若历史上存在按估算的减重，台账会以来源标记显式区分，不得伪装成实称。</p>
    </div>
    <div class="rc-card"><h2>余量扣减台账（按班次顺序）</h2>
      <table class="rc-table">
        <thead><tr><th>时间</th><th>工单</th><th>事件</th><th>来源标记</th><th>明细</th><th>操作人</th></tr></thead>
        <tbody>
          <tr v-for="e in (ledger || [])" :key="e.id">
            <td>{{ e.recorded_at }}</td>
            <td>{{ e.job_code || (e.job_id ? '#' + e.job_id : '—') }}</td>
            <td>{{ e.event_type }}</td>
            <td>
              <span v-if="e.kind === '实称扣减'" class="rc-badge rc-badge-ok">实称扣减</span>
              <span v-else class="rc-badge rc-badge-warn">{{ e.kind || '非实称' }}</span>
            </td>
            <td>{{ e.detail }}</td>
            <td>{{ e.operator }}</td>
          </tr>
          <tr v-if="!(ledger && ledger.length)">
            <td colspan="6" class="rc-hint">暂无扣减流水（RC-251201-01 空读对打后 PAIL-A01 余量仍为 132.5kg）。</td>
          </tr>
        </tbody>
      </table>
    </div>`,
};
