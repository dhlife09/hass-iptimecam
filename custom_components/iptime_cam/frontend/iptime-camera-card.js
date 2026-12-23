/* ipTIME camera card. Audio protocol: 8000 Hz, mono, signed PCM16 LE, <=10 s. */
export const VOICE_RATE = 8000;
export const MAX_VOICE_SECONDS = 10;

// HA's app.js replaces window.customElements with a scoped-registry polyfill
// before defining <home-assistant>. If this module runs first, its elements
// stay in the native registry and HA reports "Custom element doesn't exist".
// The polyfill also defines a native stand-in, so this promise settles as soon
// as the replacement is in place. Register there again, without a new import.
export function registerElement(tag, element) {
  if (!globalThis.customElements) return;
  const register = () => {
    if (!customElements.get(tag)) customElements.define(tag, element);
  };
  register();
  customElements.whenDefined("home-assistant").then(register);
}

// One live player per document; inactive previews never poll for images.
export const previewPlayback = {
  cards: new Set(), controls: new Set(), active: null,
  claim(card) {
    this.closeWatch?.();
    this.active = card;
    for (const other of this.cards) {
      other._cancelPreview();
      if (other !== card) other._stopVideo();
    }
  },
  release(card) { if (this.active === card) this.active = null; },
  openLarge(source, entity) {
    if (!source.isConnected || document.hidden || !entity?.startsWith('camera.')) return;
    // Hand off to HA's camera dialog, which has sound and fullscreen controls.
    // Tear down the inline player before HA creates its own stream.
    this.claim(null);
    for (const card of this.controls) {
      if (card._entry()?.camera_entity === entity && (card._listening || card._listenBusy)) {
        card._stopListening();
      }
    }
    // A state update during the dialog must not restart cancelled stills.
    const close = event => {
      if (event?.type === 'dialog-closed' && event.detail?.dialog !== 'ha-more-info-dialog') return;
      window.removeEventListener('dialog-closed', close, true);
      window.removeEventListener('pagehide', close);
      this.closeWatch = null;
      if (event?.type === 'dialog-closed') {
        for (const card of this.cards) card._loadPreview();
      }
    };
    this.closeWatch = close;
    window.addEventListener('dialog-closed', close, true);
    window.addEventListener('pagehide', close);
    source.dispatchEvent(new CustomEvent('hass-more-info', {
      detail: {entityId: entity, large: true}, bubbles: true, composed: true,
    }));
  },
};
let previewQueue = Promise.resolve();

export class IptimeCameraPreview extends (globalThis.HTMLElement || class {}) {
  constructor() {
    super(); this.attachShadow({mode: 'open'});
    this._visible = false; this._generation = 0;
    this._onVisibility = () => { if (document.hidden) this._suspend(); else this._loadPreview(); };
    this._onHide = () => this._suspend();
  }
  setConfig(config) {
    if (!config.entity?.startsWith('camera.')) throw new Error('카메라 entity가 필요합니다.');
    this._stopVideo(); this._cancelPreview(); this._clearImage();
    this._config = {...config}; this._failed = false;
    this.shadowRoot.innerHTML = `<style>
      :host{display:block}ha-card{overflow:hidden}button{font:inherit;cursor:pointer;color:var(--primary-text-color);background:var(--card-background-color);border:0;min-height:44px}
      .preview{display:block;position:relative;width:100%;aspect-ratio:16/9;padding:0;background:#20242a;color:white;overflow:hidden}
      img{width:100%;height:100%;object-fit:contain}.label{position:absolute;inset:auto 0 0;padding:12px;background:#0009}
      footer{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;padding:8px 12px;gap:4px 8px}
      footer button{font-size:14px;padding:0 8px;border-radius:10px;word-break:keep-all}
      #large{display:inline-flex;align-items:center;justify-content:center;gap:5px;color:var(--primary-color,#1976d2);font-weight:600;background:color-mix(in srgb,currentColor 10%,transparent)}
      #large ha-icon{--mdc-icon-size:20px}
      .hint{flex-basis:100%;font-size:12px;color:var(--secondary-text-color)}[hidden]{display:none!important}
      button:focus-visible{outline:3px solid var(--primary-color);outline-offset:-3px}
    </style><ha-card><button class="preview" id="preview" aria-label="실시간 영상 보기"><img id="image" alt="카메라 정지 화면" hidden><span class="label" id="label"></span></button>
      <div id="player" hidden></div>
      <footer>
        <span id="hint" class="hint" role="status"></span>
        <button id="refresh">정지 화면 새로고침</button><button id="stop" hidden>영상 종료</button>
        <button id="large" aria-haspopup="dialog"><ha-icon icon="mdi:fullscreen" aria-hidden="true"></ha-icon>큰 화면 · 소리</button>
      </footer></ha-card>`;
    this._el('preview').onclick = () => this._startVideo();
    this._el('refresh').onclick = () => this._loadPreview(true);
    this._el('stop').onclick = () => this._stopVideo();
    this._el('large').onclick = () => previewPlayback.openLarge(this, this._config.entity);
    this._updateLabel(); this._loadPreview();
  }
  set hass(hass) { this._hass = hass; if (this._player) this._player.hass = hass; this._updateLabel(); this._loadPreview(); }
  _el(id) { return this.shadowRoot.getElementById?.(id); }
  _updateLabel() {
    if (this._el('label')) this._el('label').textContent = `${this._config?.name || this._hass?.states[this._config?.entity]?.attributes?.friendly_name || '카메라'} · 눌러서 실시간 보기`;
  }
  getCardSize() { return 3; }
  connectedCallback() {
    previewPlayback.cards.add(this);
    document.addEventListener('visibilitychange', this._onVisibility);
    window.addEventListener('pagehide', this._onHide);
    if (globalThis.IntersectionObserver) {
      this._observer = new IntersectionObserver(entries => {
        this._visible = entries.some(entry => entry.isIntersecting && entry.intersectionRatio > 0);
        if (this._visible) this._loadPreview(); else this._suspend();
      }, {threshold: [0, 0.01]});
      this._observer.observe(this);
    } else { this._visible = true; this._loadPreview(); }
  }
  disconnectedCallback() {
    this._observer?.disconnect(); this._visible = false; this._suspend();
    document.removeEventListener('visibilitychange', this._onVisibility);
    window.removeEventListener('pagehide', this._onHide);
    previewPlayback.cards.delete(this); this._clearImage();
  }
  _canPreview() { return this.isConnected && this._visible && !document.hidden && !previewPlayback.active && !previewPlayback.closeWatch; }
  _cancelPreview() { ++this._generation; this._abort?.abort(); this._abort = null; this._pending = false; }
  _clearImage() { if (this._imageUrl) URL.revokeObjectURL(this._imageUrl); this._imageUrl = null; }
  _suspend() { this._cancelPreview(); this._stopVideo(); }
  async _loadPreview(force = false) {
    if (force) previewPlayback.closeWatch?.();
    if (!this._hass || !this._config || !this._canPreview() || this._pending || (this._imageUrl && !force) || (this._failed && !force)) return;
    const generation = ++this._generation;
    const entity = this._config.entity;
    this._pending = true; this._failed = false;
    this._el('hint').textContent = '정지 화면 대기 중 · 눌러서 실시간 보기';
    // Serial capture avoids simultaneous FFmpeg still-image processes on small hosts.
    const job = previewQueue.catch(() => {}).then(async () => {
      if (generation !== this._generation || !this._canPreview()) return;
      this._el('hint').textContent = '정지 화면을 불러오는 중…';
      const controller = this._abort = new AbortController();
      const {signal} = controller;
      // HA allows 10 s for the still itself. Bound the entire operation,
      // including any auth refresh before the HTTP request starts.
      const timeout = setTimeout(() => controller.abort(), 12000);
      try {
        const cancelled = new Promise((_, reject) => {
          signal.addEventListener('abort', () => reject(signal.reason), {once: true});
        });
        const path = `/api/camera_proxy/${encodeURIComponent(entity)}`;
        const request = this._hass.fetchWithAuth(path, {signal, cache: 'no-store'});
        const response = await Promise.race([request, cancelled]);
        if (!response.ok) throw new Error('Snapshot failed');
        const blob = await Promise.race([response.blob(), cancelled]);
        if (generation !== this._generation || !this._canPreview()) return;
        this._clearImage(); this._imageUrl = URL.createObjectURL(blob);
        this._el('image').src = this._imageUrl; this._el('image').hidden = false;
        this._el('hint').textContent = `정지 화면 · ${new Date().toLocaleTimeString()} · 자동 갱신 안 함`;
      } finally { clearTimeout(timeout); }
    });
    previewQueue = job;
    try { await job; }
    catch { if (generation === this._generation) { this._failed = true; this._el('hint').textContent = '정지 화면을 불러오지 못했습니다. 새로고침하거나 영상을 눌러주세요.'; } }
    finally { if (generation === this._generation) { this._pending = false; this._abort = null; } }
  }
  async _startVideo() {
    if (!this._hass || !this._config || !this.isConnected || !this._visible || document.hidden) return;
    previewPlayback.claim(this);
    const generation = ++this._generation;
    this._live = true;
    this._el('preview').hidden = true; this._el('refresh').hidden = true;
    this._el('player').hidden = false; this._el('stop').hidden = false;
    this._el('hint').textContent = '실시간 영상 연결 중…';
    try {
      const helpers = await window.loadCardHelpers();
      if (generation !== this._generation || !this._live || !this.isConnected || !this._visible || document.hidden || previewPlayback.active !== this) return;
      const player = helpers.createCardElement({type:'picture-entity',entity:this._config.entity,camera_view:'live',show_name:false,show_state:false,tap_action:{action:'more-info'},hold_action:{action:'none'}});
      player.addEventListener('hass-more-info', event => {
        event.stopPropagation();
        if (this._player === player) previewPlayback.openLarge(this, this._config.entity);
      });
      player.hass = this._hass; this._el('player').replaceChildren(player); this._player = player;
      this._el('hint').textContent = '영상을 누르면 큰 화면에서 소리와 함께 볼 수 있습니다.';
    } catch { if (generation === this._generation) { this._stopVideo(); this._el('hint').textContent = '영상을 불러오지 못했습니다. 다시 눌러주세요.'; } }
  }
  _stopVideo() {
    if (this._live) ++this._generation;
    this._live = false; this._player = null;
    this._el('player')?.replaceChildren();
    previewPlayback.release(this);
    if (!this._el('preview')) return;
    this._el('preview').hidden = false; this._el('refresh').hidden = false;
    this._el('player').hidden = true; this._el('stop').hidden = true;
    if (this._el('hint')) this._el('hint').textContent = this._imageUrl ? '정지 화면 · 자동 갱신 안 함' : '눌러서 실시간 보기';
  }
}
registerElement('iptime-camera-preview', IptimeCameraPreview);

export function cameraFailureMessage(entry) {
  if (entry?.reason === "Camera CAPTCHA required" || entry?.reason === "captcha_required") {
    return "카메라 캡챠 인증이 필요합니다. 설정 → 기기 및 서비스의 재인증 알림을 열어 그림의 글자를 입력하세요. 카메라 웹 화면에서 로그인해 요구가 해제되면 Home Assistant가 자동으로 연결을 다시 시도합니다.";
  }
  if (entry?.state === "loaded") return "";
  if (entry?.reason === "Camera authentication failed" || entry?.reason === "invalid_auth") {
    return "카메라 인증 오류: 아이디 또는 비밀번호를 확인하세요. 설정 → 기기 및 서비스 → ipTIME Camera Local → 해당 카메라의 재구성에서 계정 정보를 변경할 수 있습니다.";
  }
  return "카메라에 연결할 수 없습니다. 전원·네트워크와 통합 상태를 확인하세요.";
}

export class IptimeCameraStatus extends (globalThis.HTMLElement || class {}) {
  constructor() { super(); this.attachShadow({ mode: "open" }); }
  setConfig(config) {
    if (!config.entity) throw new Error("카메라 entity가 필요합니다.");
    this._config = config;
    this.shadowRoot.innerHTML = '<ha-card><p role="status" style="padding:16px;margin:0"></p></ha-card>';
    this._refresh();
  }
  set hass(hass) { this._hass = hass; this._refresh(); }
  connectedCallback() { this._refresh(); this._timer = setInterval(() => this._refresh(true), 30000); }
  disconnectedCallback() { clearInterval(this._timer); }
  getCardSize() { return 1; }
  async _refresh(force = false) {
    if (!this.isConnected || !this._hass || !this._config || this._busy) return;
    const state = this._hass.states[this._config.entity]?.state;
    if (!force && this._seen === state) return;
    this._seen = state; this._busy = true;
    const text = this.shadowRoot.querySelector('p');
    const unavailable = !state || state === 'unavailable' || state === 'unknown';
    this.hidden = !unavailable;
    if (!unavailable) { this._busy = false; return; }
    text.textContent = cameraFailureMessage(null);
    try {
      if (this._hass.user?.is_admin) {
        const registry = await this._hass.callWS({type:'config/entity_registry/list'});
        const id = registry.find(e => e.entity_id === this._config.entity)?.config_entry_id;
        const entries = await this._hass.callWS({type:'config_entries/get'});
        const entry = entries.find(e => e.entry_id === id);
        const reason = this._hass.states[this._config.entity]?.attributes?.connection_error;
        text.textContent = cameraFailureMessage(reason ? {reason} : entry) || cameraFailureMessage(null);
      }
    } catch { /* Non-admins and unavailable APIs retain the generic message. */ }
    finally { this._busy = false; }
  }
}

registerElement('iptime-camera-status', IptimeCameraStatus);

export function encodePcm16(samples) {
  const count = Math.min(samples.length, VOICE_RATE * MAX_VOICE_SECONDS);
  const bytes = new Uint8Array(count * 2);
  const view = new DataView(bytes.buffer);
  for (let i = 0; i < count; i++) {
    const value = Number.isFinite(samples[i]) ? Math.max(-1, Math.min(1, samples[i])) : 0;
    view.setInt16(i * 2, Math.round(value * (value < 0 ? 32768 : 32767)), true);
  }
  return bytes;
}

export function bytesToBase64(bytes) {
  let text = "";
  for (let i = 0; i < bytes.length; i += 8192) {
    text += String.fromCharCode(...bytes.subarray(i, i + 8192));
  }
  return btoa(text);
}

const WORKLET = `class Capture extends AudioWorkletProcessor {
  constructor() { super(); this.count = 0; }
  process(inputs) {
    const channels = inputs[0];
    if (channels?.length && this.count < sampleRate * 10) {
      const length = Math.min(channels[0].length, sampleRate * 10 - this.count);
      const mono = new Float32Array(length);
      for (const channel of channels) for (let i = 0; i < length; i++) mono[i] += channel[i] / channels.length;
      this.count += length;
      this.port.postMessage(mono, [mono.buffer]);
    }
    return true;
  }
}
registerProcessor('iptime-voice-capture', Capture);`;

const STYLE = `
  :host { display: block; }
  ha-card { overflow: hidden; color: var(--primary-text-color); }
  header, .body { padding: 16px; }
  header { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
  h2 { font-size: 20px; margin: 0; font-weight: 500; }
  nav { display: flex; border-bottom: 1px solid var(--divider-color); padding: 0 16px; }
  nav button { border: 0; border-radius: 0; background: none; }
  nav button[aria-selected="true"] { border-bottom: 3px solid var(--primary-color); }
  button, select, input { font: inherit; box-sizing: border-box; }
  button { min-height: 44px; padding: 8px 14px; border: 1px solid var(--divider-color, #bbb); border-radius: 8px; color: inherit; background: var(--card-background-color, white); cursor: pointer; }
  button:disabled { opacity: .45; cursor: default; }
  button:focus-visible, input:focus-visible, select:focus-visible { outline: 3px solid var(--primary-color); outline-offset: 2px; }
  button.primary { background: var(--primary-color, #1976d2); color: var(--text-primary-color, white); border-color: transparent; }
  button.recording { background: var(--error-color, #b3261e); color: white; }
  select, input { width: 100%; min-height: 44px; padding: 8px; border-radius: 6px; border: 1px solid var(--divider-color, #bbb); background: var(--card-background-color, white); color: inherit; }
  label { display: grid; gap: 6px; margin-bottom: 14px; }
  .ptz { display: grid; grid-template-columns: repeat(3, minmax(44px, 72px)); gap: 8px; justify-content: center; margin: 16px 0; }
  .ptz button { font-size: 20px; }
  .up { grid-column: 2; } .left { grid-column: 1; } .down { grid-column: 2; }
  .actions { display: flex; gap: 8px; flex-wrap: wrap; }
  p { line-height: 1.5; margin: 10px 0; }
  .hint { color: var(--secondary-text-color); font-size: 14px; }
  .status { padding: 0 16px 16px; min-height: 20px; overflow-wrap: anywhere; }
  [hidden] { display: none !important; }
  .qr { width: min(100%, 320px); background: white; padding: 12px; box-sizing: border-box; display: block; margin: 16px auto; }
  pre { white-space: pre-wrap; overflow-wrap: anywhere; font: inherit; }
`;

export class IptimeCameraCard extends (globalThis.HTMLElement || class {}) {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._entries = [];
    this._generation = 0;
    this._cameraGeneration = 0;
    this._listenGeneration = 0;
    this._voice = null;
    this._onPageHide = () => this._cancelRecording();
    this._onVisibility = () => { if (document.hidden) this._cancelRecording(); };
  }

  setConfig(config) {
    if (!config || typeof config !== "object") throw new Error("카드 설정이 필요합니다.");
    this._config = { ...config };
    this._entries = [];
    this._loaded = false;
    this._selected = config.entry_id || "";
    this._render();
    this._loadEntries();
  }

  set hass(hass) {
    this._hass = hass;
    if (!this.shadowRoot.firstChild && this._config) this._render();
    if (this._cameraCard) this._cameraCard.hass = hass;
    if (!this._loaded && !this._loading) this._loadEntries();
  }

  connectedCallback() {
    previewPlayback.controls.add(this);
    window.addEventListener("pagehide", this._onPageHide);
    document.addEventListener('visibilitychange', this._onVisibility);
    if (globalThis.IntersectionObserver) {
      this._visibilityObserver = new IntersectionObserver(entries => {
        if (!entries.some(entry => entry.isIntersecting)) this._cancelRecording();
      });
      this._visibilityObserver.observe(this);
    }
    this._loadEntries();
  }

  disconnectedCallback() {
    previewPlayback.controls.delete(this);
    window.removeEventListener("pagehide", this._onPageHide);
    document.removeEventListener('visibilitychange', this._onVisibility);
    this._visibilityObserver?.disconnect();
    ++this._cameraGeneration;
    this._el('stream')?.replaceChildren(); this._cameraCard = null;
    this._cancelRecording();
  }

  getCardSize() { return this._config?.show_video === false ? 5 : 8; }
  static getStubConfig() { return { type: "custom:iptime-camera-card" }; }
  _el(id) { return this.shadowRoot.getElementById(id); }
  _status(text) { if (this._el("status")) this._el("status").textContent = text; }
  _entry() { return this._entries.find((item) => item.entry_id === this._selected); }

  async _loadEntries() {
    if (!this._hass || !this._config || !this.isConnected || this._loading) return;
    this._loading = true;
    try {
      const result = await this._hass.callWS({ type: "iptime_cam/list" });
      this._entries = (result.entries || []).filter((entry) =>
        (!this._config.entry_id || entry.entry_id === this._config.entry_id) &&
        (!this._config.entity || entry.camera_entity === this._config.entity));
      this._loaded = true;
      const selected = this._entry()?.entry_id || this._entries[0]?.entry_id || "";
      if (selected !== this._selected) this._cancelRecording();
      this._selected = selected;
      this._fillEntries();
      await this._showCamera();
      if (!this._entries.length) this._status(this._config.entity || this._config.entry_id
        ? "설정한 카메라를 찾을 수 없습니다. 카드의 entity 또는 entry_id를 확인하세요."
        : "먼저 설정 → 기기 및 서비스에서 ipTIME 카메라를 추가하세요.");
      else this._status("");
    } catch (error) {
      this._loaded = true; // Explicit refresh retries, rather than every HA state update.
      this._status(`카메라 목록을 불러오지 못했습니다. ${error.message || "통합 설치 상태를 확인하세요."}`);
    } finally { this._loading = false; }
  }

  _render() {
    ++this._cameraGeneration;
    this._cancelRecording();
    this._cameraCard = null;
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><ha-card>
      <header><img src="/iptime_cam/icon.png" alt="" width="40" height="40"><h2></h2><button id="refresh" aria-label="카메라 목록 새로고침">새로고침</button></header>
      <section id="camera-panel" class="body">
        <label>카메라<select id="camera-select" aria-label="카메라 선택"></select></label>
        <div id="stream"></div>
        <div class="actions"><button id="listen">현장 소리 듣기</button><button id="large" aria-haspopup="dialog" hidden>큰 화면 · 소리</button></div>
        <audio id="listen-audio" controls preload="none" hidden aria-label="카메라 현장 소리"></audio>
        <p id="listen-hint" class="hint">소리 듣기를 켠 동안 카메라 오디오를 재생합니다.</p>
        <div class="ptz" role="group" aria-label="카메라 방향 조절">
          <button class="up" data-direction="up" aria-label="위로">↑</button>
          <button class="left" data-direction="left" aria-label="왼쪽으로">←</button>
          <button data-direction="center" aria-label="중앙으로">⌂</button>
          <button data-direction="right" aria-label="오른쪽으로">→</button>
          <button class="down" data-direction="down" aria-label="아래로">↓</button>
        </div>
        <p id="ptz-hint" class="hint">방향 버튼은 회전을 지원하는 카메라에서 사용할 수 있습니다.</p>
        <div class="actions"><button id="record">마이크 녹음</button><button id="send-voice" class="primary" disabled>음성 보내기</button><button id="discard" disabled>녹음 지우기</button></div>
        <p id="voice-hint" class="hint">최대 10초 녹음한 뒤 카메라 스피커로 보냅니다.</p>
      </section>
      <div id="status" class="status" role="status" aria-live="polite"></div>
    </ha-card>`;
    this.shadowRoot.querySelector("h2").textContent = this._config.title || "ipTIME 카메라";
    this._el("refresh").onclick = () => { this._loaded = false; this._loadEntries(); };
    this._el("camera-select").onchange = (event) => {
      this._cancelRecording(); this._selected = event.target.value; this._showCamera();
    };
    for (const button of this.shadowRoot.querySelectorAll("[data-direction]")) button.onclick = () => this._ptz(button.dataset.direction);
    this._el("record").onclick = () => this._recording ? this._stopRecording() : this._startRecording();
    this._el("listen").onclick = () => this._listening || this._listenBusy ? this._stopListening() : this._startListening();
    this._el("large").onclick = () => previewPlayback.openLarge(this, this._entry()?.camera_entity);
    this._el("send-voice").onclick = () => this._sendVoice();
    this._el("discard").onclick = () => { this._voice = null; this._updateVoice(); this._status("녹음을 지웠습니다."); };
    this._fillEntries();
  }

  _fillEntries() {
    const select = this._el("camera-select");
    if (!select) return;
    select.replaceChildren();
    for (const item of this._entries) {
      const option = document.createElement("option");
      option.value = item.entry_id; option.textContent = item.title; select.append(option);
    }
    select.value = this._selected;
    select.disabled = this._entries.length < 2;
    this._updateVoice();
    this._updatePTZ();
  }

  async _showCamera() {
    const cameraGeneration = ++this._cameraGeneration;
    const entry = this._selected;
    const entity = this._entry()?.camera_entity;
    const container = this._el("stream");
    container.replaceChildren(); this._cameraCard = null;
    this._updatePTZ(); this._updateVoice();
    container.hidden = this._config?.show_video === false;
    if (container.hidden) return;
    if (!entity) { container.textContent = "표시할 카메라 엔티티가 없습니다."; return; }
    try {
      const helpers = await window.loadCardHelpers();
      if (cameraGeneration !== this._cameraGeneration || entry !== this._selected || !this.isConnected) return;
      const card = helpers.createCardElement({ type: "custom:iptime-camera-preview", entity });
      card.hass = this._hass; container.append(card); this._cameraCard = card;
    } catch { container.textContent = "영상 카드를 불러오지 못했습니다. camera 엔티티를 확인하세요."; }
  }

  _updatePTZ() {
    const entry = this._entry();
    for (const button of this.shadowRoot.querySelectorAll("[data-direction]")) button.disabled = !entry || entry.ptz === false || !!this._ptzBusy;
    if (this._el("ptz-hint")) this._el("ptz-hint").textContent = entry?.ptz === false ? "이 카메라는 회전을 지원하지 않습니다." : "방향 버튼은 회전을 지원하는 카메라에서 사용할 수 있습니다.";
  }
  async _ptz(direction) {
    if (!this._entry() || this._entry().ptz === false || this._ptzBusy) return;
    this._ptzBusy = true; this._updatePTZ();
    try {
      await this._hass.callWS({ type: "iptime_cam/ptz", entry_id: this._selected, direction });
      this._status("방향 조절 요청을 보냈습니다.");
    } catch (error) { this._status(`방향 조절 실패: ${error.message || "카메라 연결을 확인하세요."}`); }
    finally { this._ptzBusy = false; this._updatePTZ(); }
  }

  _updateVoice() {
    if (!this._el("record")) return;
    const available = !!this._entry();
    this._el("large").hidden = this._config?.show_video !== false;
    this._el("large").disabled = !this._entry()?.camera_entity || !!this._recording || !!this._starting;
    this._el("listen").disabled = !available || !!this._recording || !!this._starting;
    this._el("record").disabled = !available || !!this._starting || !!this._voiceBusy || !!this._sending;
    this._el("record").textContent = this._recording ? "녹음 마치기" : "마이크 녹음";
    this._el("record").classList.toggle("recording", !!this._recording);
    this._el("send-voice").disabled = !available || !this._voice || !!this._recording || !!this._voiceBusy || !!this._sending;
    this._el("discard").disabled = !this._voice || !!this._voiceBusy || !!this._sending;
  }

  async _startRecording() {
    if (this._starting || this._recording || this._voiceBusy || this._sending || !this._entry()) return;
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      this._status("마이크 사용에는 HTTPS로 접속한 Home Assistant와 브라우저 마이크 권한이 필요합니다."); return;
    }
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx || !window.AudioWorkletNode) { this._status("이 브라우저는 마이크 녹음을 지원하지 않습니다."); return; }
    const generation = ++this._generation;
    this._stopListening();
    this._voice = null; this._starting = true; this._updateVoice();
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true }, video: false });
      if (generation !== this._generation || !this.isConnected) { stream.getTracks().forEach((t) => t.stop()); return; }
      this._mediaStream = stream;
      this._audioContext = new AudioCtx();
      const context = this._audioContext;
      await context.resume();
      const url = URL.createObjectURL(new Blob([WORKLET], { type: "application/javascript" }));
      try { await context.audioWorklet.addModule(url); } finally { URL.revokeObjectURL(url); }
      if (generation !== this._generation) return;
      this._sampleRate = context.sampleRate; this._chunks = []; this._sampleCount = 0;
      this._source = context.createMediaStreamSource(stream);
      this._capture = new AudioWorkletNode(context, "iptime-voice-capture");
      this._capture.port.onmessage = (event) => {
        if (generation !== this._generation || !this._recording) return;
        const remaining = Math.max(0, this._sampleRate * MAX_VOICE_SECONDS - this._sampleCount);
        const samples = event.data.subarray(0, remaining);
        this._chunks.push(samples); this._sampleCount += samples.length;
      };
      this._mute = context.createGain(); this._mute.gain.value = 0;
      this._source.connect(this._capture); this._capture.connect(this._mute); this._mute.connect(context.destination);
      this._recording = true; this._startedAt = performance.now();
      this._recordTimer = setTimeout(() => this._stopRecording(), MAX_VOICE_SECONDS * 1000);
      this._countTimer = setInterval(() => {
        const left = Math.max(0, MAX_VOICE_SECONDS - Math.floor((performance.now() - this._startedAt) / 1000));
        this._el("voice-hint").textContent = `녹음 중 · ${left}초 남음`;
      }, 250);
      this._status("녹음 중입니다. 마친 뒤 음성 보내기를 눌러주세요.");
    } catch (error) {
      if (generation === this._generation) {
        await this._releaseAudio();
        this._status(`마이크를 사용할 수 없습니다. ${error.name === "NotAllowedError" ? "브라우저에서 마이크 권한을 허용하세요." : "마이크 연결과 브라우저 설정을 확인하세요."}`);
      }
    } finally {
      if (generation === this._generation) { this._starting = false; this._updateVoice(); }
    }
  }

  async _releaseAudio() {
    clearTimeout(this._recordTimer); clearInterval(this._countTimer);
    for (const node of [this._source, this._capture, this._mute]) { try { node?.disconnect(); } catch {} }
    if (this._capture) this._capture.port.onmessage = null;
    this._mediaStream?.getTracks().forEach((track) => track.stop());
    const context = this._audioContext;
    this._source = this._capture = this._mute = this._mediaStream = this._audioContext = null;
    if (context && context.state !== "closed") { try { await context.close(); } catch {} }
  }

  async _stopRecording() {
    if (!this._recording) return;
    this._recording = false; this._voiceBusy = true; this._updateVoice();
    const generation = this._generation;
    const chunks = this._chunks; const count = this._sampleCount; const rate = this._sampleRate;
    this._chunks = [];
    await this._releaseAudio();
    try {
      if (!count) throw new Error("녹음된 소리가 없습니다.");
      const offline = new OfflineAudioContext(1, Math.min(VOICE_RATE * MAX_VOICE_SECONDS, Math.ceil(count * VOICE_RATE / rate)), VOICE_RATE);
      const buffer = offline.createBuffer(1, count, rate); const channel = buffer.getChannelData(0);
      let offset = 0; for (const chunk of chunks) { channel.set(chunk, offset); offset += chunk.length; }
      const source = offline.createBufferSource(); source.buffer = buffer; source.connect(offline.destination); source.start();
      const rendered = await offline.startRendering();
      if (generation !== this._generation || !this.isConnected) return;
      this._voice = encodePcm16(rendered.getChannelData(0));
      this._el("voice-hint").textContent = `${(this._voice.length / 2 / VOICE_RATE).toFixed(1)}초 녹음 완료. 음성 보내기를 누르면 카메라에서 재생합니다.`;
      this._status("녹음이 준비됐습니다.");
    } catch (error) { if (generation === this._generation) this._status(error.message || "녹음 변환에 실패했습니다."); }
    finally { if (generation === this._generation) { this._voiceBusy = false; this._updateVoice(); } }
  }

  _cancelRecording() {
    ++this._generation;
    this._recording = this._starting = this._voiceBusy = false;
    this._voice = null; this._chunks = [];
    this._stopListening();
    void this._releaseAudio();
    this._updateVoice();
    if (this._el("voice-hint")) this._el("voice-hint").textContent = "최대 10초 녹음한 뒤 카메라 스피커로 보냅니다.";
  }

  async _sendVoice() {
    if (!this._voice || this._voiceBusy || this._sending || !this._entry()) return;
    this._stopListening();
    this._sending = true; this._updateVoice();
    const audio = bytesToBase64(this._voice); this._voice = null;
    try {
      await this._hass.callWS({ type: "iptime_cam/voice", entry_id: this._selected, audio });
      this._status("음성을 카메라로 보냈습니다.");
    } catch (error) { this._status(`음성 전송 실패: ${error.message || "카메라 연결을 확인하세요."}`); }
    finally { this._sending = false; this._updateVoice(); }
  }

  _stopListening() {
    ++this._listenGeneration;
    const audio = this._el("listen-audio");
    if (audio) { audio.pause(); audio.removeAttribute("src"); audio.load(); audio.hidden = true; audio.onerror = null; }
    this._listening = this._listenBusy = false;
    if (this._el("listen")) this._el("listen").textContent = "현장 소리 듣기";
    if (this._el("listen-hint")) this._el("listen-hint").textContent = "소리 듣기를 켠 동안 카메라 오디오를 재생합니다.";
  }

  async _startListening() {
    if (!this._entry() || this._recording || this._starting || this._listenBusy) return;
    const generation = ++this._listenGeneration;
    this._listenBusy = true;
    this._el("listen").textContent = "듣기 취소";
    const audio = this._el("listen-audio");
    try {
      const result = await this._hass.callWS({
        type: "auth/sign_path", path: `/api/iptime_cam/audio/${encodeURIComponent(this._selected)}`, expires: 60,
      });
      if (generation !== this._listenGeneration || !this.isConnected) return;
      audio.src = this._hass.hassUrl ? this._hass.hassUrl(result.path) : result.path;
      audio.hidden = false;
      audio.onerror = () => {
        this._stopListening();
        this._status("현장 소리를 재생하지 못했습니다. 카메라 연결과 HA의 FFmpeg 설정을 확인하세요.");
      };
      this._listening = true; this._el("listen").textContent = "듣기 종료";
      this._el("listen-hint").textContent = "현장 소리 재생 중에는 영상 카드의 소리를 꺼두면 중복 재생을 피할 수 있습니다.";
      try { await audio.play(); }
      catch (error) {
        if (generation !== this._listenGeneration) return;
        if (error.name === "NotAllowedError") this._status("아래 오디오 재생 버튼을 눌러 현장 소리를 들으세요.");
        else throw error;
      }
    } catch (error) {
      if (generation === this._listenGeneration) { this._stopListening(); this._status("현장 소리를 연결하지 못했습니다. 관리자 계정과 카메라 상태를 확인하세요."); }
    } finally { if (generation === this._listenGeneration) this._listenBusy = false; }
  }


}

registerElement("iptime-camera-card", IptimeCameraCard);
if (globalThis.customElements && !window.customCards?.some(card => card.type === "iptime-camera-card")) {
  window.customCards = window.customCards || [];
  window.customCards.push({ type: "iptime-camera-card", name: "ipTIME 카메라", description: "실시간 영상, 방향 조절과 음성 보내기" });
}
