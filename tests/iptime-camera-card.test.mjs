import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

// Load the browser module without requiring a repo-wide Node package configuration.
const source = await readFile(new URL("../custom_components/iptime_cam/frontend/iptime-camera-card.js", import.meta.url), "utf8");
const { encodePcm16, bytesToBase64, MAX_VOICE_SECONDS, VOICE_RATE, IptimeCameraCard, IptimeCameraPreview, previewPlayback, cameraFailureMessage, registerElement } = await import(`data:text/javascript;base64,${Buffer.from(source).toString("base64")}`);

test("a missing card module recovers on reconnect and a late primary cannot register twice", async t => {
  t.mock.timers.enable({apis: ["setTimeout"]});
  const old = ["window", "navigator", "customElements"].map(key =>
    [key, Object.getOwnPropertyDescriptor(globalThis, key)]);
  t.after(() => {
    for (const [key, descriptor] of old) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else delete globalThis[key];
    }
  });
  globalThis.window = new EventTarget();
  Object.defineProperty(globalThis, "navigator", {configurable: true, value: {onLine: false}});
  const tags = ["iptime-camera-preview", "iptime-camera-status", "iptime-camera-card"];
  const pending = new Map(tags.map(tag => [tag, Promise.withResolvers()]));
  const registered = new Map();
  globalThis.customElements = {
    get: tag => registered.get(tag),
    whenDefined: tag => pending.get(tag)?.promise ?? new Promise(() => {}),
    define(tag, ctor) {
      assert.ok(!registered.has(tag));
      registered.set(tag, ctor);
      pending.get(tag).resolve(ctor);
    },
  };
  await import("../custom_components/iptime_cam/frontend/iptime-camera-recovery.js");
  t.mock.timers.tick(4000);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(registered.size, 0);
  navigator.onLine = true;
  window.dispatchEvent(new Event("online"));
  await Promise.all(tags.map(tag => customElements.whenDefined(tag)));
  const recovered = new Map(registered);
  await import("../custom_components/iptime_cam/frontend/iptime-camera-card.js");
  assert.deepEqual(registered, recovered);
  assert.equal(window.customCards.length, 1);
});

test("cards registered before HA swaps the element registry are registered again", async t => {
  const old = Object.getOwnPropertyDescriptor(globalThis, "customElements");
  t.after(() => {
    if (old) Object.defineProperty(globalThis, "customElements", old);
    else delete globalThis.customElements;
  });
  const homeAssistant = Promise.withResolvers();
  const registry = () => {
    const elements = new Map();
    return {elements, get: tag => elements.get(tag), whenDefined: () => homeAssistant.promise,
      define(tag, ctor) { assert.ok(!elements.has(tag)); elements.set(tag, ctor); }};
  };
  const native = registry(), scoped = registry();
  class Card {}
  globalThis.customElements = native;
  registerElement("iptime-fixture", Card);
  assert.equal(native.get("iptime-fixture"), Card);
  globalThis.customElements = scoped;
  assert.equal(scoped.get("iptime-fixture"), undefined);
  homeAssistant.resolve();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(scoped.get("iptime-fixture"), Card);
  // Loaded after the swap: one registration, no duplicate define.
  registerElement("iptime-fixture", class {});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(scoped.get("iptime-fixture"), Card);
});

test("authentication failures are distinguished from offline and loaded entries", () => {
  assert.match(cameraFailureMessage({state:'setup_retry',reason:'Camera CAPTCHA required'}), /캡챠/);
  assert.match(cameraFailureMessage({reason:'captcha_required'}), /자동으로/);
  assert.match(cameraFailureMessage({state:'setup_error',reason:'Camera authentication failed'}), /인증 오류/);
  assert.doesNotMatch(cameraFailureMessage({state:'setup_retry',reason:'Connection refused'}), /인증 오류/);
  assert.equal(cameraFailureMessage({state:'loaded'}), '');
  assert.doesNotMatch(cameraFailureMessage(null), /인증 오류/);
});

function previewFixture(entity = 'camera.fixture') {
  const nodes = Object.fromEntries(['player','preview','refresh','stop','hint','image'].map(id => [id, {hidden:false, children:[], replaceChildren(...children) {this.children = children;}}]));
  const card = Object.create(IptimeCameraPreview.prototype);
  Object.assign(card, {_generation:0, _visible:true, isConnected:true, _config:{entity},
    _hass:{states:{},fetchWithAuth:(path, options) => fetch(path, options)}, _el:id => nodes[id]});
  previewPlayback.cards.add(card);
  return {card,nodes};
}

async function previewEnvironment(run) {
  const oldWindow=globalThis.window, oldDocument=globalThis.document, oldFetch=globalThis.fetch;
  globalThis.document={hidden:false};
  globalThis.window=new EventTarget();
  window.loadCardHelpers=async()=>({createCardElement:config=>Object.assign(new EventTarget(), {config})});
  let requests=0;
  globalThis.fetch=async()=>{requests++;return {ok:true,blob:async()=>new Blob(['fixture'])};};
  try {await run(()=>requests);}
  finally {
    previewPlayback.closeWatch?.();
    for (const card of previewPlayback.cards) {card._suspend();card._clearImage();}
    previewPlayback.cards.clear();previewPlayback.controls.clear();previewPlayback.active=null;
    globalThis.window=oldWindow;globalThis.document=oldDocument;globalThis.fetch=oldFetch;
  }
}

test('previews capture once, never create live players and do not poll on HA updates', async()=>{
  await previewEnvironment(async requests=>{
    const {card,nodes}=previewFixture();await card._loadPreview();await card._loadPreview();
    assert.equal(requests(),1);assert.equal(nodes.player.children.length,0);assert.ok(card._imageUrl);
    await card._loadPreview(true);assert.equal(requests(),2);
  });
});

test('only the clicked camera is live; competing previews and refresh requests stop',async()=>{
  await previewEnvironment(async requests=>{
    const a=previewFixture('camera.a'), b=previewFixture('camera.b');
    await a.card._startVideo();assert.equal(a.nodes.player.children[0].config.entity,'camera.a');
    await b.card._loadPreview(true);assert.equal(requests(),0);
    await b.card._startVideo();assert.equal(a.nodes.player.children.length,0);assert.equal(a.card._live,false);
    assert.equal(b.nodes.player.children[0].config.entity,'camera.b');
    b.card._visible=false;b.card._suspend();assert.equal(b.nodes.player.children.length,0);assert.equal(previewPlayback.active,null);
    b.card._visible=true;await b.card._loadPreview();assert.equal(b.nodes.player.children.length,0);
  });
});

test('tapping live video hands off once to HA with controls and stops same-camera audio', async()=>{
  await previewEnvironment(async()=>{
    const {card,nodes}=previewFixture('camera.second');
    const opened=[];
    card.dispatchEvent=event=>{
      assert.equal(nodes.player.children.length,0);
      assert.equal(event.type,'hass-more-info');
      assert.ok(event.bubbles && event.composed);
      opened.push(event.detail);
    };
    const stopped=[];
    for(const entity of ['camera.first','camera.second']){
      previewPlayback.controls.add({
        _entry:()=>({camera_entity:entity}), _listenBusy:true,
        _stopListening:()=>stopped.push(entity),
      });
    }
    await card._startVideo();
    const player=nodes.player.children[0];
    assert.equal(player.config.tap_action.action,'more-info');
    player.dispatchEvent(new CustomEvent('hass-more-info'));
    player.dispatchEvent(new CustomEvent('hass-more-info'));
    assert.deepEqual(opened,[{entityId:'camera.second',large:true}]);
    assert.deepEqual(stopped,['camera.second']);
    assert.equal(card._live,false);
    assert.equal(previewPlayback.active,null);
  });
});

test('large view can open directly, cancelling a pending live player on another card',async()=>{
  await previewEnvironment(async requests=>{
    const a=previewFixture('camera.a'), b=previewFixture('camera.b');
    const opened=[];
    b.card.dispatchEvent=event=>opened.push(event.detail);
    let resolve;
    window.loadCardHelpers=()=>new Promise(r=>{resolve=r;});
    const pending=a.card._startVideo();
    previewPlayback.openLarge(b.card,b.card._config.entity);
    resolve({createCardElement:()=>assert.fail('late inline player')});
    await pending;
    assert.equal(requests(),0);
    assert.equal(a.nodes.player.children.length,0);
    assert.equal(b.nodes.player.children.length,0);
    previewPlayback.openLarge(b.card,undefined);
    document.hidden=true;
    previewPlayback.openLarge(b.card,'camera.b');
    assert.deepEqual(opened,[{entityId:'camera.b',large:true}]);
  });
});

test('camera stills stay paused until the HA camera dialog closes',async()=>{
  await previewEnvironment(async requests=>{
    const {card}=previewFixture();
    card.dispatchEvent=()=>{};
    previewPlayback.openLarge(card,card._config.entity);
    window.dispatchEvent(new CustomEvent('dialog-closed',{detail:{dialog:'another-dialog'}}));
    await card._loadPreview();
    assert.equal(requests(),0);
    window.dispatchEvent(new CustomEvent('dialog-closed',{detail:{dialog:'ha-more-info-dialog'}}));
    await new Promise(r=>setImmediate(r));
    assert.equal(requests(),1);
    assert.ok(card._imageUrl);
  });
});

test('hidden and offscreen previews do not request images or live streams',async()=>{
  await previewEnvironment(async requests=>{
    const {card,nodes}=previewFixture();card._visible=false;await card._loadPreview();await card._startVideo();
    card._visible=true;document.hidden=true;await card._loadPreview();await card._startVideo();
    assert.equal(requests(),0);assert.equal(nodes.player.children.length,0);
  });
});

test('late helper resolution cannot revive an offscreen or deselected stream',async()=>{
  await previewEnvironment(async()=>{
    let resolve;window.loadCardHelpers=()=>new Promise(r=>{resolve=r;});
    const {card,nodes}=previewFixture();const pending=card._startVideo();card._visible=false;card._suspend();
    resolve({createCardElement:config=>({config})});await pending;
    assert.equal(nodes.player.children.length,0);assert.equal(card._live,false);
  });
});

test('live playback cancels a stalled authenticated still and releases the queue',async()=>{
  await previewEnvironment(async requests=>{
    const {card}=previewFixture(), other=previewFixture('camera.other');
    let signal, resolve;
    card._hass.fetchWithAuth=(path, options)=>{
      assert.equal(path,'/api/camera_proxy/camera.fixture');
      assert.equal(options.cache,'no-store');
      signal=options.signal;
      return new Promise(r=>{resolve=r;});
    };
    const pending=card._loadPreview();
    await new Promise(r=>setImmediate(r));
    await card._startVideo();
    assert.ok(signal.aborted);
    await pending;
    assert.equal(requests(),0);
    card._stopVideo();
    await other.card._loadPreview();
    assert.equal(requests(),1);
    resolve({ok:true,blob:async()=>new Blob(['late'])});
    await new Promise(r=>setImmediate(r));
    assert.ok(!card._imageUrl);
    assert.ok(other.card._imageUrl);
  });
});

test('a timeout before HTTP starts cannot block a second visible camera', async t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  await previewEnvironment(async requests=>{
    const a=previewFixture('camera.a'), b=previewFixture('camera.b');
    a.card._hass.fetchWithAuth=()=>new Promise(()=>{});
    const pending=Promise.all([a.card._loadPreview(),b.card._loadPreview()]);
    await new Promise(r=>setImmediate(r));
    assert.equal(requests(),0);
    t.mock.timers.tick(12000);
    await pending;
    assert.equal(a.card._failed,true);
    assert.equal(requests(),1);
    assert.ok(b.card._imageUrl);
  });
});

test("PCM is signed 16-bit little-endian with no WAV header", () => {
  const bytes = encodePcm16(new Float32Array([-1, -0.5, 0, 0.5, 1]));
  assert.deepEqual([...bytes], [0, 128, 0, 192, 0, 0, 0, 64, 255, 127]);
  assert.equal(bytes.length, 10);
});

test("invalid and clipped input cannot overflow PCM samples", () => {
  const bytes = encodePcm16(new Float32Array([-2, 2, NaN, Infinity]));
  const view = new DataView(bytes.buffer);
  assert.deepEqual([0, 2, 4, 6].map((offset) => view.getInt16(offset, true)), [-32768, 32767, 0, 0]);
});

test("payload capped to ten seconds at the camera's verified sample rate", () => {
  assert.equal(VOICE_RATE, 8000);
  assert.equal(MAX_VOICE_SECONDS, 10);
  assert.equal(encodePcm16(new Float32Array(100_000)).length, 160_000);
  assert.equal(encodePcm16(new Float32Array()).length, 0);
});

test("full-size binary payload survives base64 without call-stack overflow", () => {
  const bytes = Uint8Array.from({ length: 160_000 }, (_, i) => i % 256);
  assert.deepEqual(Buffer.from(bytesToBase64(bytes), "base64"), Buffer.from(bytes));
});

test("audio teardown stops microphone tracks, disconnects nodes and closes context", async () => {
  const card = Object.create(IptimeCameraCard.prototype);
  let stopped = 0, disconnected = 0, closed = 0;
  card._source = { disconnect() { disconnected++; } };
  card._capture = { disconnect() { disconnected++; }, port: { onmessage() {} } };
  card._mute = { disconnect() { disconnected++; } };
  card._mediaStream = { getTracks: () => [{ stop() { stopped++; } }] };
  card._audioContext = { state: "running", async close() { closed++; } };
  await card._releaseAudio();
  assert.equal(stopped, 1);
  assert.equal(disconnected, 3);
  assert.equal(closed, 1);
  assert.equal(card._mediaStream, null);
  assert.equal(card._audioContext, null);
  await card._releaseAudio(); // Repeated cleanup remains safe.
  assert.equal(stopped, 1);
});

test("leaving the card while permission is pending stops the late microphone stream", async () => {
  const oldWindow = globalThis.window;
  const oldNavigator = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  let resolvePermission;
  const permission = new Promise((resolve) => { resolvePermission = resolve; });
  let stopped = 0, createdContext = 0;
  globalThis.window = { isSecureContext: true, AudioWorkletNode: class {}, AudioContext: class { constructor() { createdContext++; } } };
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { mediaDevices: { getUserMedia: () => permission } } });
  try {
    const card = Object.create(IptimeCameraCard.prototype);
    Object.assign(card, { _generation: 0, isConnected: true, _entry: () => ({}), _updateVoice() {}, _status() {}, _el: () => null });
    const start = card._startRecording();
    card._cancelRecording();
    card.isConnected = false;
    resolvePermission({ getTracks: () => [{ stop() { stopped++; } }] });
    await start;
    assert.equal(stopped, 1);
    assert.equal(createdContext, 0);
    assert.equal(card._voice, null);
    assert.equal(card._recording, false);
  } finally {
    globalThis.window = oldWindow;
    if (oldNavigator) Object.defineProperty(globalThis, "navigator", oldNavigator);
    else delete globalThis.navigator;
  }
});

test("initial camera render attaches an on-demand preview rather than live video", async () => {
  const oldWindow = globalThis.window;
  const attached = [];
  const container = { replaceChildren() {}, append(card) { attached.push(card); } };
  IptimeCameraCard.prototype.attachShadow = function () { this.shadowRoot = {}; };
  globalThis.window = { loadCardHelpers: async () => ({ createCardElement: (config) => ({ config }) }) };
  try {
    const card = new IptimeCameraCard();
    assert.equal(card._cameraGeneration, 0);
    Object.assign(card, { _selected: "entry", _config: {}, _entry: () => ({ camera_entity: "camera.fixture" }),
      _el: () => container, _updatePTZ() {}, _updateVoice() {}, isConnected: true, _hass: {} });
    await card._showCamera();
    assert.equal(attached.length, 1);
    assert.equal(attached[0].config.type, "custom:iptime-camera-preview");
    assert.equal(attached[0].config.camera_view, undefined);
    assert.equal(attached[0].config.entity, "camera.fixture");
    assert.equal(attached[0].hass, card._hass);
  } finally {
    delete IptimeCameraCard.prototype.attachShadow;
    globalThis.window = oldWindow;
  }
});

test("cancelled signed audio request never opens a late listening stream", async () => {
  let resolveSign;
  const sign = new Promise((resolve) => { resolveSign = resolve; });
  let playCalls = 0, loadCalls = 0;
  const audio = { pause() {}, removeAttribute() {}, load() { loadCalls++; }, play() { playCalls++; } };
  const button = { textContent: "" };
  const card = Object.create(IptimeCameraCard.prototype);
  Object.assign(card, { _listenGeneration: 0, _selected: "entry", isConnected: true,
    _entry: () => ({}), _hass: { callWS: () => sign }, _status() {},
    _el: (id) => id === "listen-audio" ? audio : button });
  const start = card._startListening();
  card._stopListening();
  resolveSign({ path: "/api/iptime_cam/audio/entry?authSig=fixture" });
  await start;
  assert.equal(playCalls, 0);
  assert.equal(loadCalls, 1);
  assert.equal(audio.src, undefined);
  assert.equal(card._listening, false);
});

const cameras = [
  { entry_id: "first", camera_entity: "camera.first", title: "First", ptz: true },
  { entry_id: "second", camera_entity: "camera.second", title: "Second", ptz: true },
];

async function withCameraList(config, run) {
  const oldWindow = globalThis.window;
  const attached = [], requests = [];
  const container = { replaceChildren() { attached.length = 0; }, append(card) { attached.push(card); } };
  const audio = { play: async () => {}, pause() {}, removeAttribute() {}, load() {} };
  const button = {};
  globalThis.window = { loadCardHelpers: async () => ({ createCardElement: (config) => ({ config }) }) };
  const card = Object.create(IptimeCameraCard.prototype);
  Object.assign(card, {
    _config: config, _selected: config.entry_id || "", _entries: [], _cameraGeneration: 0,
    _listenGeneration: 0, isConnected: true, _fillEntries() {}, _updatePTZ() {}, _updateVoice() {},
    _cancelRecording() { this._voice = null; this.cancelled = (this.cancelled || 0) + 1; },
    _status(text) { this.status = text; },
    _el: (id) => id === "stream" ? container : id === "listen-audio" ? audio : button,
    _hass: { async callWS(request) {
      requests.push(request);
      if (request.type === "iptime_cam/list") return { entries: cameras };
      if (request.type === "auth/sign_path") return { path: request.path };
      return {};
    } },
  });
  try { await run({ card, attached, requests, audio }); }
  finally { globalThis.window = oldWindow; }
}

test("a pinned entity keeps video, PTZ, listening and voice on the same second camera", async () => {
  await withCameraList({ entity: "camera.second" }, async ({ card, attached, requests }) => {
    await card._loadEntries();
    assert.equal(card._selected, "second");
    assert.deepEqual(card._entries.map((e) => e.entry_id), ["second"]);
    assert.equal(attached[0].config.entity, "camera.second");
    await card._ptz("left");
    await card._startListening();
    card._voice = new Uint8Array(4);
    await card._sendVoice();
    assert.equal(requests.find((r) => r.type === "iptime_cam/ptz").entry_id, "second");
    assert.equal(requests.find((r) => r.type === "auth/sign_path").path, "/api/iptime_cam/audio/second");
    assert.equal(requests.find((r) => r.type === "iptime_cam/voice").entry_id, "second");
  });
});

test("missing or contradictory pinned cameras never fall back to another device", async () => {
  for (const config of [{ entity: "camera.missing" }, { entry_id: "missing" },
    { entity: "camera.first", entry_id: "second" }]) {
    await withCameraList(config, async ({ card, attached, requests }) => {
      await card._loadEntries();
      assert.equal(card._selected, "");
      assert.equal(attached.length, 0);
      assert.equal(card._entry(), undefined);
      await card._ptz("left");
      card._voice = new Uint8Array(4);
      await card._sendVoice();
      await card._startListening();
      assert.deepEqual(requests.map((r) => r.type), ["iptime_cam/list"]);
    });
  }
});

test("controls-only card opens no video player and retains the selected voice and PTZ target", async () => {
  await withCameraList({ entity: "camera.second", show_video: false }, async ({ card, attached, requests }) => {
    globalThis.window.loadCardHelpers = () => { throw new Error("Controls-only must not create a video player"); };
    await card._loadEntries();
    assert.equal(attached.length, 0);
    assert.equal(card._el("stream").hidden, true);
    assert.equal(card._selected, "second");
    await card._ptz("left");
    await card._startListening();
    card._voice = new Uint8Array(4);
    await card._sendVoice();
    assert.equal(requests.find((r) => r.type === "iptime_cam/ptz").entry_id, "second");
    assert.equal(requests.find((r) => r.type === "auth/sign_path").path, "/api/iptime_cam/audio/second");
    assert.equal(requests.find((r) => r.type === "iptime_cam/voice").entry_id, "second");
    card._config.show_video = true;
    globalThis.window.loadCardHelpers = async () => ({ createCardElement: config => ({ config }) });
    await card._showCamera();
    assert.equal(card._el("stream").hidden, false);
    assert.equal(attached[0].config.entity, "camera.second");
  });
});

test("an unpinned card preserves selection on refresh and clears voice if it must change", async () => {
  await withCameraList({}, async ({ card, attached }) => {
    card._selected = "second";
    card._voice = new Uint8Array(4);
    await card._loadEntries();
    assert.equal(card._selected, "second");
    assert.equal(card._entries.length, 2);
    assert.equal(card.cancelled, undefined);
    assert.equal(attached[0].config.entity, "camera.second");
    card._selected = "removed";
    await card._loadEntries();
    assert.equal(card._selected, "first");
    assert.equal(card._voice, null);
    assert.equal(card.cancelled, 1);
    assert.equal(attached[0].config.entity, "camera.first");
  });
});
