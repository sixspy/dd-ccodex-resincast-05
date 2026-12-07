const { createApp } = Vue;

createApp({
  components: {
    LoginGate, MetricDashboard, JobsDesk, CureDesk, InventoryDesk, QaDesk, HandbookPanel,
  },
  data() {
    return {
      user: null,
      tab: 'dash',
      tiles: {},
      busyBays: 0,
      lowPails: 0,
      weightQuality: null,
      jobs: [],
      bays: [],
      pails: [],
      ledger: [],
      slips: [],
      samples: [],
      handbook: [],
      molds: [],
      flash: '',
      flashErr: false,
      modal: null,
      pourForm: { job_id: 1, vacuum_kpa: 90, clamp_ok: true },
      claimForm: { job_id: 1, mold_id: 1, lane: 'A' },
      weightForm: {
        job_id: 1,
        scale_reading_g: '',
        screen_blank: false,
        estimate_g: 920,
        estimate_source: '昨日记录 RC-251130-T1（MOLD-A-01）',
      },
    };
  },
  async mounted() {
    if (RcApi.token) {
      try {
        const me = await RcApi.json('/api/me');
        this.user = me.user;
        await this.refresh();
      } catch (_) {
        RcApi.setToken('');
      }
    }
  },
  methods: {
    onLogin(u) { this.user = u; this.refresh(); },
    logout() { RcApi.setToken(''); this.user = null; },
    async refresh() {
      this.flash = '';
      const m = await RcApi.metrics();
      this.tiles = m.tiles;
      this.busyBays = m.busy_bays;
      this.lowPails = m.low_pails;
      this.weightQuality = m.weight_quality || null;
      const j = await RcApi.jobs();
      this.jobs = j.items;
      const b = await RcApi.bays();
      this.bays = b.items;
      const p = await RcApi.pails();
      this.pails = p.items;
      try {
        const l = await RcApi.inventoryLedger();
        this.ledger = l.items || [];
      } catch (_) { this.ledger = []; }
      try {
        const s = await RcApi.estimateSlips();
        this.slips = s.items || [];
      } catch (_) { this.slips = []; }
      const s = await RcApi.samples();
      this.samples = s.items;
      const h = await RcApi.handbook();
      this.handbook = h.sections;
      const molds = await RcApi.molds();
      this.molds = molds.items;
    },
    openPour() { this.modal = 'pour'; },
    openClaim() { this.modal = 'claim'; },
    openWeight() { this.modal = 'weight'; },
    closeModal() { this.modal = null; },
    async submitPour() {
      try {
        await RcApi.pour(this.pourForm);
        this.flash = '浇注动作已提交';
        this.flashErr = false;
        this.closeModal();
        await this.refresh();
      } catch (e) {
        this.flash = e.message;
        this.flashErr = true;
      }
    },
    async submitClaim() {
      try {
        await RcApi.claimMold(this.claimForm);
        this.flash = '占模成功';
        this.flashErr = false;
        this.closeModal();
        await this.refresh();
      } catch (e) {
        this.flash = e.message;
        this.flashErr = true;
      }
    },
    async submitWeight() {
      const f = this.weightForm;
      const payload = { job_id: Number(f.job_id), estimate_source: f.estimate_source || '' };
      if (f.screen_blank) {
        // 空读：如实上报屏幕空白；即便带了估算数，服务端事务闸也会拒绝，绝不落正式栏
        payload.screen_blank = true;
        payload.scale_reading_g = null;
        payload.pour_weight_g = null;
        payload.estimate_g = f.estimate_g === '' || f.estimate_g == null ? null : Number(f.estimate_g);
      } else {
        if (f.scale_reading_g === '' || f.scale_reading_g == null) {
          this.flash = '地磅回传克数为空：按空读处理，禁止用估算/昨日皮重顶替';
          this.flashErr = true;
          return;
        }
        payload.screen_blank = false;
        payload.scale_reading_g = Number(f.scale_reading_g);
        payload.estimate_g = f.estimate_g === '' ? null : Number(f.estimate_g);
      }
      try {
        const r = await RcApi.pourWeight(payload);
        this.flash = `称重已写入正式重量栏：${r.job.pour_weight_g} g（来源：${r.job.weight_source}）`;
        this.flashErr = false;
        this.closeModal();
        await this.refresh();
      } catch (e) {
        // 空读拒绝文案直接上屏：屏幕空读时估算纸条贴不上地磅
        this.flash = e.message;
        this.flashErr = true;
      }
    },
    async saveShadowSlip() {
      const f = this.weightForm;
      if (f.estimate_g === '' || f.estimate_g == null) {
        this.flash = '请填写估算克数再存影子条';
        this.flashErr = true;
        return;
      }
      try {
        const r = await RcApi.saveEstimateSlip({
          job_id: Number(f.job_id),
          estimate_g: Number(f.estimate_g),
          source_label: f.estimate_source || '估算纸条',
          note: '地磅空读，估算仅存影子条',
        });
        this.flash = `影子估算条 ${r.slip.slip_code} 已登记（${r.slip.estimate_g}g）：非实称，未进正式重量栏、未扣料桶余量`;
        this.flashErr = false;
        this.closeModal();
        await this.refresh();
      } catch (e) {
        this.flash = e.message;
        this.flashErr = true;
      }
    },
  },
  template: `
    <div class="rc-shell">
      <login-gate v-if="!user" @ok="onLogin" />
      <template v-else>
        <header class="rc-topbar">
          <div class="rc-brand">树脂冷铸 · {{ user.display_name }}</div>
          <nav class="rc-nav">
            <button :class="{active: tab==='dash'}" @click="tab='dash'">指标台</button>
            <button :class="{active: tab==='jobs'}" @click="tab='jobs'">工单</button>
            <button :class="{active: tab==='cure'}" @click="tab='cure'">固化</button>
            <button :class="{active: tab==='inv'}" @click="tab='inv'">料桶</button>
            <button :class="{active: tab==='qa'}" @click="tab='qa'">硬度</button>
            <button :class="{active: tab==='book'}" @click="tab='book'">须知</button>
            <button class="rc-btn-ghost" @click="logout">退出</button>
          </nav>
        </header>
        <div v-if="flash" :class="['rc-flash', flashErr ? 'err' : 'ok']">{{ flash }}</div>
        <metric-dashboard v-show="tab==='dash'" :tiles="tiles" :busy-bays="busyBays" :low-pails="lowPails"
          :weight-quality="weightQuality"
          @open-pour="openPour" @open-claim="openClaim" @open-weight="openWeight" />
        <jobs-desk v-show="tab==='jobs'" :items="jobs" />
        <cure-desk v-show="tab==='cure'" :items="bays" />
        <inventory-desk v-show="tab==='inv'" :items="pails" :ledger="ledger" />
        <qa-desk v-show="tab==='qa'" :items="samples" />
        <handbook-panel v-show="tab==='book'" :sections="handbook" />
        <div v-if="modal==='pour'" class="rc-modal-backdrop" @click.self="closeModal">
          <div class="rc-modal">
            <h2>开浇注</h2>
            <div class="rc-field"><label>工单ID</label><input type="number" v-model.number="pourForm.job_id" /></div>
            <div class="rc-field"><label>真空 kPa</label><input type="number" v-model.number="pourForm.vacuum_kpa" /></div>
            <div class="rc-field"><label>合模到位</label><input type="checkbox" v-model="pourForm.clamp_ok" /></div>
            <button class="rc-btn-primary" @click="submitPour">确认浇注</button>
            <button class="rc-btn-ghost" @click="closeModal">取消</button>
          </div>
        </div>
        <div v-if="modal==='claim'" class="rc-modal-backdrop" @click.self="closeModal">
          <div class="rc-modal">
            <h2>占模具</h2>
            <div class="rc-field"><label>工单ID</label><input type="number" v-model.number="claimForm.job_id" /></div>
            <div class="rc-field"><label>模具ID</label><input type="number" v-model.number="claimForm.mold_id" /></div>
            <div class="rc-field"><label>车道</label><input v-model="claimForm.lane" /></div>
            <button class="rc-btn-primary" @click="submitClaim">确认占用</button>
            <button class="rc-btn-ghost" @click="closeModal">取消</button>
          </div>
        </div>
        <div v-if="modal==='weight'" class="rc-modal-backdrop" @click.self="closeModal">
          <div class="rc-modal rc-modal-wide">
            <h2>地磅称重录入</h2>
            <div class="rc-banner-warn">
              主链路规则：称重空读禁用估算树脂顶替。屏幕空白/回传空白时，
              昨日皮重与估算纸条只能存影子条，不得写入正式重量栏、不得扣料桶余量。
            </div>
            <div class="rc-field"><label>工单ID（RC-251201-01 = 1）</label><input type="number" v-model.number="weightForm.job_id" /></div>
            <div class="rc-field">
              <label><input type="checkbox" v-model="weightForm.screen_blank" /> 地磅屏幕空白 · 称重回传空白（空读）</label>
            </div>
            <div class="rc-field">
              <label>地磅实称回传克数（空读时留空）</label>
              <input type="number" v-model.number="weightForm.scale_reading_g" :disabled="weightForm.screen_blank" placeholder="例如 1480" />
            </div>
            <div class="rc-field">
              <label>估算纸条克数（昨日皮重/抄录值，仅入影子条）</label>
              <input type="number" v-model.number="weightForm.estimate_g" placeholder="例如 920" />
            </div>
            <div class="rc-field"><label>估算来源</label><input v-model="weightForm.estimate_source" /></div>
            <div class="rc-modal-actions">
              <button class="rc-btn-primary" @click="submitWeight">提交地磅称重（实称入正式栏）</button>
              <button class="rc-btn-ghost" @click="saveShadowSlip">只存影子估算条</button>
              <button class="rc-btn-ghost" @click="closeModal">关闭</button>
            </div>
            <div v-if="slips.length" class="rc-slip-list">
              <h3>影子估算条（{{ slips.length }}）</h3>
              <table class="rc-table">
                <thead><tr><th>条号</th><th>工单</th><th>估算g</th><th>状态</th></tr></thead>
                <tbody>
                  <tr v-for="s in slips.slice(0, 8)" :key="s.id">
                    <td>{{ s.slip_code }}</td>
                    <td>#{{ s.job_id }}</td>
                    <td>{{ s.estimate_g }}</td>
                    <td><span :class="s.status === '影子' ? 'rc-badge rc-badge-warn' : 'rc-badge rc-badge-ok'">{{ s.status }}</span></td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </template>
    </div>
  `,
}).mount('#app');
