// ===== 前端交互 (Alpine.js 组件) =====
function app() {
  return {
    // 登录态
    loggedIn: false,
    nickname: '...',
    uid: '',
    // 二维码
    qrKey: null,
    qrCode: '',
    qrStatus: '正在生成二维码...',
    qrPlaceholder: '正在生成二维码...',
    qrBusy: false,
    qrExpired: false,
    pollTimer: null,
    sse: null,
    // 步骤/面板
    step: 1,
    panel: 'source',
    source: 'playlist',
    // 歌单/歌曲
    playlists: [],
    playlistHint: '加载中...',
    allSongs: [],
    selected: [],
    // 分类
    classified: [],
    catFilter: '__all__',
    classifyPct: 0,
    classifyMsg: '准备中',
    classifyTotal: 0,
    classifyStopping: false,
    // 日志
    logLines: [],
    busy: false,
    // 设置
    settingsOpen: false,
    cfg: { baseUrl: '', apiKey: '', model: '', categoriesText: '' },
    cfgHasKey: false,
    testRes: { type: '', msg: '' },
    // 分类标签(主界面内联编辑)
    categories: [],
    catInput: '',
    catSaving: false,

    // ---------- 初始化 ----------
    async init() {
      this.connectLogs();
      this.loadCategories();
      // 先检查是否有已保存的登录态 (免重扫)
      try {
        const r = await fetch('/api/session');
        const s = await r.json();
        if (s.status === 'login' && s.nickname) {
          this.nickname = s.nickname;
          this.uid = s.uid || '';
          this.loggedIn = true;
          this.qrStatus = '已恢复登录';
          this.logLines.push(`[${this._now()}] 已恢复登录: ${this.nickname} (uid=${this.uid || '未知'})`);
          // 验证 cookie 是否还有效:尝试拉歌单
          this.loadPlaylists();
          return;
        }
      } catch (e) { /* ignore, fall through to login */ }
      await this.startLogin();
    },

    // ---------- 终端日志 (SSE) ----------
    connectLogs() {
      this.sse = new EventSource('/api/logs/stream');
      this.sse.onmessage = (e) => {
        const data = JSON.parse(e.data);
        if (data.line) {
          this.logLines.push(data.line);
          if (this.logLines.length > 500) this.logLines.shift();
          // 分类进度解析:"分类中 21-40 / 1000 ..."
          if (this.panel === 'classifying') {
            const m = String(data.line).match(/分类中\s+(\d+)-(\d+)\s*\/\s*(\d+)/);
            if (m) {
              const cur = parseInt(m[2], 10);
              const tot = this.classifyTotal || parseInt(m[3], 10);
              this.classifyPct = Math.min(99, Math.round((cur / tot) * 100));
              this.classifyMsg = `已分类 ${cur} / ${tot} 首`;
            }
          }
          // 忙碌指示
          if (/中\.\.\.|开始|分类中|拉取|创建/.test(data.line)) this.busy = true;
          else if (/✅|完成|失败|错误|⏹/.test(data.line)) this.busy = false;
          this.$nextTick(() => {
            const term = document.getElementById('terminal');
            if (term) term.scrollTop = term.scrollHeight;
          });
        }
      };
      this.sse.onerror = () => { setTimeout(() => this.connectLogs(), 2000); };
    },
    lineType(line) {
      if (/✅|完成|成功|已创建|全部完成/.test(line)) return 'ok';
      if (/⚠️|失败|错误|ERR|🚫|风控|拦截/.test(line)) return 'err';
      return '';
    },

    // ---------- 统一错误 ----------
    async readError(resp, fallback) {
      let data = {};
      try { data = await resp.json(); } catch (_) {}
      if (data && data.isRisk) {
        const msg = (data.error || '') + '\n\n这是网易云的设备风控拦截,不是程序故障。\n建议:\n• 等待 1~24 小时后重试\n• 切换网络/开关 VPN 后重试\n• 暂停同账号在手机 App 上的操作';
        this.qrStatus = '🚫 风控拦截,请稍后重试';
        this.qrExpired = true;
        alert(msg);
        return new Error(data.error || fallback || '风控拦截');
      }
      return new Error((data && data.error) || fallback || `请求失败 (${resp.status})`);
    },

    // ---------- 扫码登录 ----------
    async startLogin() {
      if (this.pollTimer) { clearInterval(this.pollTimer); this.pollTimer = null; }
      this.qrBusy = true;
      this.qrCode = '';
      this.qrPlaceholder = '正在生成二维码...';
      this.qrStatus = '请稍候';
      this.qrExpired = false;
      try {
        const r = await fetch('/api/qr/start');
        if (!r.ok) throw await this.readError(r, '生成二维码失败');
        const data = await r.json();
        this.qrKey = data.key;
        this.qrCode = data.qrcode;
        this.qrStatus = '请使用网易云 App 扫码';
        this.pollQr();
      } catch (e) {
        if (!String(e.message).includes('风控')) this.qrStatus = '生成失败: ' + e.message;
        this.qrExpired = true;
      } finally {
        this.qrBusy = false;
      }
    },
    pollQr() {
      if (this.pollTimer) clearInterval(this.pollTimer);
      this.pollTimer = setInterval(async () => {
        try {
          const r = await fetch(`/api/qr/check?key=${this.qrKey}`);
          if (!r.ok) {
            const err = await this.readError(r, '扫码状态查询失败');
            if (String(err.message).includes('风控')) clearInterval(this.pollTimer);
            return;
          }
          const data = await r.json();
          const code = data.code;
          if (code === 801) this.qrStatus = '等待扫码...';
          else if (code === 802) this.qrStatus = '已扫描,请在手机上确认';
          else if (code === 803) {
            clearInterval(this.pollTimer);
            this.qrStatus = '授权成功!';
            this.onLoginSuccess(data.nickname, data.uid);
          } else if (code === 800) {
            clearInterval(this.pollTimer);
            this.qrStatus = '二维码已过期';
            this.qrExpired = true;
          } else if (code === 804) {
            clearInterval(this.pollTimer);
            this.qrStatus = '⚠️ 登录凭证不完整,请刷新二维码重新扫码';
            this.qrExpired = true;
          }
        } catch (e) { /* 瞬时网络错误,忽略 */ }
      }, 1500);
    },
    onLoginSuccess(nickname, uid) {
      this.nickname = nickname || '我';
      this.uid = uid || '';
      this.logLines.push(`[${this._now()}] 已登录: ${this.nickname} (uid=${this.uid || '未知'})`);
      setTimeout(() => { this.loggedIn = true; this.loadPlaylists(); }, 700);
    },
    _now() {
      const d = new Date();
      return [d.getHours(), d.getMinutes(), d.getSeconds()].map(n => String(n).padStart(2, '0')).join(':');
    },

    // ---------- 歌单 ----------
    async loadPlaylists() {
      this.playlistHint = '加载中...';
      this.playlists = [];
      try {
        const r = await fetch('/api/playlists');
        if (!r.ok) throw await this.readError(r, '加载歌单失败');
        const data = await r.json();
        this.playlists = data.playlists || [];
        this.playlistHint = this.playlists.length ? '点击选择一个歌单' : '没有歌单';
      } catch (e) {
        this.playlistHint = e.message;
      }
    },
    async loadSongsFromPlaylist(p) {
      this.playlistHint = `正在拉取「${p.name}」的曲目...`;
      try {
        const r = await fetch(`/api/playlist/${p.id}/songs`);
        if (!r.ok) throw await this.readError(r, '拉取曲目失败');
        const data = await r.json();
        this.allSongs = data.songs || [];
        this.selected = this.allSongs.map(() => false);
        this.source = 'select';
      } catch (e) {
        this.playlistHint = e.message;
      }
    },
    switchSource(tab) {
      // 从「手动选择」切回「整个歌单」时,清空已加载的歌曲与勾选状态
      if (this.source === 'select' && tab === 'playlist') {
        this.allSongs = [];
        this.selected = [];
      }
      this.source = tab;
    },
    // 「上一步」:手动选择模式已加载歌曲时,回到歌单列表重新选歌单
    backToPlaylistList() {
      this.allSongs = [];
      this.selected = [];
      this.source = 'playlist';
    },

    // ---------- 选择 ----------
    get selectedCount() { return this.selected.filter(Boolean).length; },
    get allSelected() {
      return this.allSongs.length > 0 && this.selected.length === this.allSongs.length
        && this.selected.every(Boolean);
    },
    get canClassify() {
      if (this.source === 'playlist') return this.allSongs.length > 0;
      return this.selectedCount > 0;
    },
    get readyHint() {
      if (this.source === 'playlist') {
        return this.allSongs.length ? `将分类整个歌单共 ${this.allSongs.length} 首` : '请先从歌单加载歌曲';
      }
      return this.selectedCount > 0 ? `准备分类 ${this.selectedCount} 首歌曲` : '选择歌曲后点击「开始分类」';
    },
    // 全选切换(响应式驱动,换歌单/返回时 selected 重置后 checkbox 自动取消)
    toggleAll() {
      const next = !this.allSelected;
      this.selected = this.allSongs.map(() => next);
    },

    // ---------- 分类 ----------
    async startClassify() {
      if (!await this.ensureConfigured()) return;
      let songs;
      if (this.source === 'playlist') songs = this.allSongs;
      else songs = this.allSongs.filter((_, i) => this.selected[i]);
      if (!songs.length) return;
      this.panel = 'classifying';
      this.step = 2;
      this.classifyTotal = songs.length;
      this.classifyPct = 5;
      this.classifyMsg = `准备分类 ${songs.length} 首…`;
      this.classifyStopping = false;
      try {
        const r = await fetch('/api/classify', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ songs }),
        });
        if (!r.ok) throw await this.readError(r, '分类失败');
        const data = await r.json();
        this.classified = data.songs;
        this.catFilter = '__all__';
        this.panel = 'preview';
        this.step = 3;
        if (data.stopped) {
          this.logLines.push(`[${this._now()}] 已停止分类,保留 ${this.classified.length} 首,可预览或返回重选`);
        }
      } catch (e) {
        if (!String(e.message).includes('风控')) alert('分类失败: ' + e.message);
        this.panel = 'source';
        this.step = 1;
      }
    },
    async stopClassify() {
      if (this.classifyStopping) return;
      this.classifyStopping = true;
      this.classifyMsg = '正在停止,等待当前批次完成…';
      try {
        await fetch('/api/classify/stop', { method: 'POST' });
      } catch (e) { /* 忽略,分类请求结束后会自然返回 */ }
    },

    // ---------- 预览 ----------
    get usedCategories() { return [...new Set(this.classified.map(s => s.category))]; },
    get allCategoryOptions() {
      // 用过的类别 + 配置类别(去重) + 未分类兜底
      const set = new Set(this.classified.map(s => s.category));
      return [...set].filter(c => c && c !== '未分类').concat(['未分类']);
    },
    countInCat(c) { return this.classified.filter(s => s.category === c).length; },
    backToSource() { this.panel = 'source'; this.step = 1; },

    // ---------- 建歌单 ----------
    async buildPlaylists() {
      const groups = {};
      this.classified.forEach(s => {
        const c = s.category || '未分类';
        (groups[c] = groups[c] || []).push(s);
      });
      const groupArr = Object.entries(groups).map(([name, songs]) => ({ name, songs }));
      const preview = groupArr.map(g => `「${g.name}」${g.songs.length}首`).join('、');
      if (!confirm(`确认创建以下歌单吗?\n\n${preview}\n\n将在你的网易云账号创建/更新这些歌单。`)) return;
      this.panel = 'source'; this.step = 4;
      try {
        const r = await fetch('/api/build', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ groups: groupArr }),
        });
        if (!r.ok) throw await this.readError(r, '建歌单失败');
        const data = await r.json();
        const ok = (data.report || []).filter(x => x.status === 'ok').length;
        alert(`完成!成功创建/更新 ${ok} 个歌单。\n详见下方日志。`);
        this.panel = 'source'; this.step = 1;
      } catch (e) {
        if (!String(e.message).includes('风控')) alert('建歌单失败: ' + e.message);
        this.panel = 'preview'; this.step = 3;
      }
    },

    // ---------- 分类标签(主界面内联编辑) ----------
    async loadCategories() {
      try {
        const r = await fetch('/api/config');
        const cfg = await r.json();
        this.categories = cfg.categories || [];
      } catch (e) { /* ignore */ }
    },
    async saveCategories(list) {
      this.catSaving = true;
      try {
        const r = await fetch('/api/config', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ categories: list }),
        });
        const data = await r.json();
        if (data.ok) this.categories = list;
        else alert('保存分类标签失败');
      } catch (e) { alert('保存分类标签失败: ' + e.message); }
      finally { this.catSaving = false; }
    },
    addCategory() {
      const c = (this.catInput || '').trim();
      if (!c) return;
      if (this.categories.includes(c)) { this.catInput = ''; return; }
      this.saveCategories([...this.categories, c]);
      this.catInput = '';
    },
    removeCategory(c) {
      this.saveCategories(this.categories.filter(x => x !== c));
    },
    // 回车时从输入框批量解析(逗号分隔)
    addCategoryFromInput() {
      const arr = (this.catInput || '').split(',').map(s => s.trim()).filter(Boolean);
      if (!arr.length) return;
      const merged = [...this.categories];
      for (const c of arr) if (!merged.includes(c)) merged.push(c);
      this.saveCategories(merged);
      this.catInput = '';
    },
    async resetCategories() {
      if (!confirm('重置为默认分类标签?当前自定义标签将被覆盖。')) return;
      try {
        const r = await fetch('/api/config/categories/reset', { method: 'POST' });
        const data = await r.json();
        if (data.ok) this.categories = data.categories;
        else alert('重置失败');
      } catch (e) { alert('重置失败: ' + e.message); }
    },

    // ---------- 设置 ----------
    async openSettings() {
      const r = await fetch('/api/config');
      const cfg = await r.json();
      this.cfg.baseUrl = cfg.ai.baseUrl || '';
      this.cfg.apiKey = '';
      this.cfg.model = cfg.ai.model || '';
      this.cfgHasKey = cfg.ai.apiKey === '***已设置***';
      this.testRes = { type: '', msg: '' };
      this.settingsOpen = true;
    },
    async saveConfig() {
      const body = { ai: { baseUrl: this.cfg.baseUrl.trim(), model: this.cfg.model.trim() } };
      if (this.cfg.apiKey) body.ai.apiKey = this.cfg.apiKey.trim();
      const r = await fetch('/api/config', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      const data = await r.json();
      if (data.ok) { this.settingsOpen = false; this.logLines.push(`[${this._now()}] AI 配置已保存`); }
      else alert('保存失败');
    },
    async testConfig() {
      this.testRes = { type: '', msg: '测试中...' };
      const body = {
        baseUrl: this.cfg.baseUrl.trim(),
        model: this.cfg.model.trim(),
        apiKey: this.cfg.apiKey.trim() || '***已设置***',
      };
      try {
        const r = await fetch('/api/config/test', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
        const data = await r.json();
        if (data.ok) this.testRes = { type: 'ok', msg: '✓ 连接成功,模型回复: ' + data.reply };
        else this.testRes = { type: 'err', msg: '✗ ' + data.error };
      } catch (e) {
        this.testRes = { type: 'err', msg: '✗ ' + e.message };
      }
    },
    async ensureConfigured() {
      const r = await fetch('/api/config');
      const cfg = await r.json();
      if (!cfg.ai.baseUrl || !cfg.ai.model || cfg.ai.apiKey === '') {
        alert('请先在「⚙️ AI 设置」中配置 base_url、api_key 和模型');
        this.openSettings();
        return false;
      }
      return true;
    },

    // ---------- 退出 ----------
    async logout() {
      await fetch('/api/logout', { method: 'POST' });
      location.reload();
    },

    // ---------- 工具 ----------
    fmtDur(ms) {
      if (!ms) return '';
      const s = Math.floor(ms / 1000);
      return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
    },
  };
}
