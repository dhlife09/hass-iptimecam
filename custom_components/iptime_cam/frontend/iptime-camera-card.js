/* ipTIME camera card. Audio protocol: 8000 Hz, mono, signed PCM16 LE, <=10 s. */
export const VOICE_RATE = 8000;
export const MAX_VOICE_SECONDS = 10;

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
    this._tab = "camera";
    this._generation = 0;
    this._cameraGeneration = 0;
    this._listenGeneration = 0;
    this._voice = null;
    this._onPageHide = () => this._cancelRecording();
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
    window.addEventListener("pagehide", this._onPageHide);
    this._loadEntries();
  }

  disconnectedCallback() {
    window.removeEventListener("pagehide", this._onPageHide);
    this._cancelRecording();
    this._clearQR();
    this._clearPasswords();
  }

  getCardSize() { return 8; }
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
    this._clearQR();
    this._cameraCard = null;
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><ha-card>
      <header><h2></h2><button id="refresh" aria-label="카메라 목록 새로고침">새로고침</button></header>
      <nav role="tablist" aria-label="카메라 기능">
        <button id="camera-tab" role="tab" aria-controls="camera-panel" aria-selected="true">카메라</button>
        <button id="setup-tab" role="tab" aria-controls="setup-panel" aria-selected="false">Wi-Fi 연결</button>
      </nav>
      <section id="camera-panel" role="tabpanel" aria-labelledby="camera-tab" class="body">
        <label>카메라<select id="camera-select" aria-label="카메라 선택"></select></label>
        <div id="stream"></div>
        <div class="actions"><button id="listen">현장 소리 듣기</button></div>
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
      <section id="setup-panel" role="tabpanel" aria-labelledby="setup-tab" class="body" hidden>
        <p>QR 연결 대기 상태의 카메라에 아래 QR을 보여주세요. 이미 연결된 카메라의 Wi-Fi를 바꾸는 기능은 아닙니다.</p>
        <form id="qr-form" autocomplete="off">
          <label>Wi-Fi 이름 (2.4 GHz)<input name="ssid" required maxlength="32" autocomplete="off"></label>
          <label>Wi-Fi 비밀번호<input name="wifi_password" type="password" required autocomplete="new-password"></label>
          <label>카메라 관리자 계정<input name="username" required autocomplete="off"></label>
          <label>카메라 관리자 비밀번호<input name="password" type="password" required autocomplete="new-password"></label>
          <button id="make-qr" class="primary" type="submit">연결 QR 만들기</button>
        </form>
        <div id="qr-result" hidden><img id="qr-image" class="qr" alt="카메라 Wi-Fi 연결용 QR"><label>연결 확인 키<input id="qr-key" readonly></label><button id="clear-qr">QR 지우기</button></div>
        <p class="hint">입력한 비밀번호는 카드 설정이나 브라우저 저장소에 저장하지 않습니다. QR에도 연결 정보가 들어 있으니 사용 후 지워주세요.</p>
        <details><summary>원격 네트워크의 브리지로 검색</summary>
          <label>브리지 주소<input id="bridge-url" type="url" placeholder="http://100.x.x.x:포트" autocomplete="off"></label>
          <label>브리지 토큰<input id="bridge-token" type="password" autocomplete="new-password"></label>
          <p class="hint">같은 네트워크에서 검색할 때는 비워두세요. 원격 검색에는 별도로 설치한 검색 브리지가 필요합니다.</p>
        </details>
        <div class="actions"><button id="discover">카메라 찾기</button></div>
        <pre id="discovery" aria-live="polite"></pre>
      </section>
      <div id="status" class="status" role="status" aria-live="polite"></div>
    </ha-card>`;
    this.shadowRoot.querySelector("h2").textContent = this._config.title || "ipTIME 카메라";
    this._el("refresh").onclick = () => { this._loaded = false; this._loadEntries(); };
    for (const tab of ["camera", "setup"]) this._el(`${tab}-tab`).onclick = () => this._setTab(tab);
    this._el("camera-select").onchange = (event) => {
      this._cancelRecording(); this._selected = event.target.value; this._showCamera();
    };
    for (const button of this.shadowRoot.querySelectorAll("[data-direction]")) button.onclick = () => this._ptz(button.dataset.direction);
    this._el("record").onclick = () => this._recording ? this._stopRecording() : this._startRecording();
    this._el("listen").onclick = () => this._listening || this._listenBusy ? this._stopListening() : this._startListening();
    this._el("send-voice").onclick = () => this._sendVoice();
    this._el("discard").onclick = () => { this._voice = null; this._updateVoice(); this._status("녹음을 지웠습니다."); };
    this._el("qr-form").onsubmit = (event) => { event.preventDefault(); this._makeQR(); };
    this._el("clear-qr").onclick = () => this._clearQR();
    this._el("discover").onclick = () => this._discover();
    this._fillEntries();
    this._setTab(this._tab);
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

  _setTab(tab) {
    if (this._tab !== tab) { this._cancelRecording(); this._clearQR(); this._clearPasswords(); }
    this._tab = tab;
    for (const name of ["camera", "setup"]) {
      this._el(`${name}-panel`).hidden = name !== tab;
      this._el(`${name}-tab`).setAttribute("aria-selected", String(name === tab));
    }
  }

  async _showCamera() {
    const cameraGeneration = ++this._cameraGeneration;
    const entry = this._selected;
    const entity = this._entry()?.camera_entity;
    const container = this._el("stream");
    container.replaceChildren(); this._cameraCard = null;
    this._updatePTZ(); this._updateVoice();
    if (!entity) { container.textContent = "표시할 카메라 엔티티가 없습니다."; return; }
    try {
      const helpers = await window.loadCardHelpers();
      if (cameraGeneration !== this._cameraGeneration || entry !== this._selected || !this.isConnected) return;
      const card = helpers.createCardElement({ type: "picture-entity", entity, camera_view: "live", show_name: false, show_state: false });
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

  _clearPasswords() {
    const form = this._el("qr-form");
    if (form) for (const input of form.querySelectorAll('input[type="password"]')) input.value = "";
    if (this._el("bridge-token")) this._el("bridge-token").value = "";
  }
  _clearQR() {
    if (this._qrUrl) URL.revokeObjectURL(this._qrUrl);
    this._qrUrl = null;
    if (this._el("qr-result")) this._el("qr-result").hidden = true;
    this._el("qr-image")?.removeAttribute("src");
    if (this._el("qr-key")) this._el("qr-key").value = "";
  }
  async _makeQR() {
    const form = this._el("qr-form");
    if (!form.reportValidity() || this._qrBusy) return;
    this._qrBusy = true; this._el("make-qr").disabled = true;
    const generation = this._generation;
    this._clearQR();
    try {
      const values = Object.fromEntries(new FormData(form));
      const result = await this._hass.callWS({ type: "iptime_cam/qr", ...values });
      if (generation !== this._generation || !this.isConnected || this._tab !== "setup") return;
      this._qrUrl = URL.createObjectURL(new Blob([result.svg], { type: "image/svg+xml" }));
      this._el("qr-image").src = this._qrUrl; this._el("qr-key").value = String(result.key || "");
      this._el("qr-result").hidden = false;
      this._status("카메라에 QR을 보여준 뒤 연결 안내음을 기다려주세요.");
    } catch (error) { this._status(`QR 생성 실패: ${error.message || "입력값을 확인하세요."}`); }
    finally { this._clearPasswords(); this._qrBusy = false; this._el("make-qr").disabled = false; }
  }
  async _discover() {
    const bridgeURL = this._el("bridge-url");
    if (!bridgeURL.reportValidity()) return;
    const button = this._el("discover"); button.disabled = true;
    this._el("discovery").textContent = "카메라를 찾는 중입니다…";
    try {
      const request = { type: "iptime_cam/discover" };
      if (bridgeURL.value.trim()) {
        request.bridge_url = bridgeURL.value.trim();
        request.bridge_token = this._el("bridge-token").value;
      }
      const result = await this._hass.callWS(request);
      const items = Array.isArray(result) ? result : result.devices || [];
      this._el("discovery").textContent = items.length ? items.map((item) => [item.name || item.model || "카메라", item.host || item.ip || item.address, item.http_port || item.port, item.serial].filter(Boolean).join(" · ")).join("\n") : "발견된 카메라가 없습니다. Tailscale 프록시 너머의 카메라는 브리지로 검색하거나 주소로 직접 추가하세요.";
    } catch (error) { this._el("discovery").textContent = `검색 실패: ${error.message || "네트워크 연결을 확인하세요."}`; }
    finally { this._el("bridge-token").value = ""; button.disabled = false; }
  }
}

if (globalThis.customElements && !customElements.get("iptime-camera-card")) {
  customElements.define("iptime-camera-card", IptimeCameraCard);
  window.customCards = window.customCards || [];
  window.customCards.push({ type: "iptime-camera-card", name: "ipTIME 카메라", description: "실시간 영상, 방향 조절, 음성 보내기와 Wi-Fi 연결 QR" });
}
