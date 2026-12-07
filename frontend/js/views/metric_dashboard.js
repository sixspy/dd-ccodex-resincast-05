const MetricDashboard = {
  props: ['tiles', 'busyBays', 'lowPails', 'weightQuality'],
  emits: ['open-pour', 'open-claim', 'open-weight'],
  template: `
    <section>
      <div class="rc-tiles">
        <div class="rc-tile" v-for="(n, label) in tiles" :key="label">
          <h3>{{ label }}</h3>
          <div class="num">{{ n }}</div>
        </div>
      </div>
      <div class="rc-card rc-weight-quality" v-if="weightQuality">
        <h2>称重质量 · 实称与估算严格分列</h2>
        <div class="rc-wq-grid">
          <div class="rc-wq-item ok">
            <span class="rc-wq-label">地磅实称产量（计实产）</span>
            <span class="rc-wq-num">{{ weightQuality.actual_pour_g }} g</span>
            <span class="rc-wq-sub">{{ weightQuality.actual_jobs }} 单已验证 · 浇注中未称 {{ weightQuality.pouring_unweighed }} 单</span>
          </div>
          <div class="rc-wq-item warn">
            <span class="rc-wq-label">影子估算条（非实称 · 不计实产）</span>
            <span class="rc-wq-num">{{ weightQuality.shadow_estimate_g }} g</span>
            <span class="rc-wq-sub">{{ weightQuality.shadow_slips }} 张待升正 · 已升正 {{ weightQuality.promoted_slips }} · 作废 {{ weightQuality.void_slips }}</span>
          </div>
        </div>
        <p class="rc-wq-basis">口径：{{ weightQuality.production_basis }}。空读屏亮着时，估算纸条不得贴上地磅。</p>
      </div>
      <div class="rc-actions">
        <button class="rc-btn-primary" @click="$emit('open-weight')">称重录入（空读禁顶替）</button>
        <button class="rc-btn-primary" @click="$emit('open-pour')">开浇注</button>
        <button class="rc-btn-ghost" @click="$emit('open-claim')">占模具</button>
      </div>
      <div class="rc-card">
        <p>固化房占用：{{ busyBays }} 间 · 低余量料桶：{{ lowPails }} 桶</p>
      </div>
    </section>
  `,
};
