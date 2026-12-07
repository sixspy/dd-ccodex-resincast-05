const RcApi = {
  token: localStorage.getItem('rc_token') || '',
  setToken(t) {
    this.token = t || '';
    if (t) localStorage.setItem('rc_token', t);
    else localStorage.removeItem('rc_token');
  },
  headers() {
    return this.token ? { 'X-Token': this.token } : {};
  },
  async json(url, opts = {}) {
    const res = await fetch(url, {
      ...opts,
      headers: { 'Content-Type': 'application/json', ...this.headers(), ...(opts.headers || {}) },
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || data.detail || res.statusText);
    return data;
  },
  login(username, password) {
    return this.json('/api/login', { method: 'POST', body: JSON.stringify({ username, password }) });
  },
  metrics() { return this.json('/api/metrics/summary'); },
  jobs(status) {
    const q = status ? `?status=${encodeURIComponent(status)}` : '';
    return this.json('/api/jobs' + q);
  },
  molds() { return this.json('/api/molds'); },
  pails() { return this.json('/api/inventory/pails'); },
  bays() { return this.json('/api/cure/bays'); },
  samples(jobId) {
    const q = jobId ? `?job_id=${jobId}` : '';
    return this.json('/api/qa/samples' + q);
  },
  claimMold(body) {
    return this.json('/api/actions/claim-mold', { method: 'POST', body: JSON.stringify(body) });
  },
  pour(body) {
    return this.json('/api/actions/pour', { method: 'POST', body: JSON.stringify(body) });
  },
  pourWeight(body) {
    return this.json('/api/actions/pour-weight', { method: 'POST', body: JSON.stringify(body) });
  },
  saveEstimateSlip(body) {
    return this.json('/api/actions/estimate-slip', { method: 'POST', body: JSON.stringify(body) });
  },
  estimateSlips(jobId) {
    const q = jobId ? `?job_id=${encodeURIComponent(jobId)}` : '';
    return this.json('/api/estimate-slips' + q);
  },
  voidEstimateSlip(id, reason) {
    return this.json(`/api/actions/estimate-slip/${id}/void`, {
      method: 'POST', body: JSON.stringify({ reason: reason || '' }),
    });
  },
  inventoryLedger() {
    return this.json('/api/inventory/ledger');
  },
  enterCure(body) {
    return this.json('/api/actions/enter-cure', { method: 'POST', body: JSON.stringify(body) });
  },
  draftJob(body) {
    return this.json('/api/jobs/draft', { method: 'POST', body: JSON.stringify(body) });
  },
  handbook() { return this.json('/api/handbook'); },
  openCuts() { return this.json('/api/open-cuts'); },
};
