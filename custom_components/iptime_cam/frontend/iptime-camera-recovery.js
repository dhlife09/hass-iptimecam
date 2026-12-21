// HA imports extra modules independently. A failed import cannot retry itself.
// Give the main script a head start before HA shows its error card at 2 s.
const tags = ["iptime-camera-preview", "iptime-camera-status", "iptime-camera-card"];
const ready = () => tags.every(tag => customElements.get(tag));

if (!ready()) {
  let attempts = 0;
  let timer = setTimeout(recover, 1000);

  function cleanup() {
    clearTimeout(timer);
    window.removeEventListener("online", recover);
  }

  function recover() {
    clearTimeout(timer);
    if (ready() || attempts >= 2) return cleanup();
    if (!navigator.onLine) return; // Wait for the online event.
    // A failed URL may stay in the document's module map. Use the stable
    // manual route, with a distinct module URL for each bounded retry.
    const url = new URL("./iptime-camera-card.js", import.meta.url);
    url.searchParams.set("retry", String(++attempts));
    import(url.href).catch(error => {
      if (!ready()) console.warn("ipTIME camera card retry failed", error);
    });
    if (attempts < 2) timer = setTimeout(recover, 3000);
    else cleanup();
  }

  window.addEventListener("online", recover);
  Promise.all(tags.map(tag => customElements.whenDefined(tag))).then(cleanup);
}
