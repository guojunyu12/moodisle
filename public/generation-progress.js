export function watchGeneration(api, requestId, active, report) {
  const abort = new AbortController();
  const path = "/api/web/generation-progress?request_id=" + encodeURIComponent(requestId);
  let timer = setTimeout(poll, 300);
  async function poll() {
    if (abort.signal.aborted || !active()) return;
    try {
      const { stage } = await api(path, { signal: abort.signal, cache: "no-store" });
      if (!abort.signal.aborted && active() && stage) report(stage);
      if (stage === "ready") return;
    } catch {
      // The generation response remains authoritative if a status read fails.
    }
    if (!abort.signal.aborted && active()) timer = setTimeout(poll, 800);
  }
  return () => {
    clearTimeout(timer);
    abort.abort();
  };
}

export function downloadPreview(url, onProgress) {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("GET", url);
    request.responseType = "blob";
    request.onprogress = ({ lengthComputable, loaded, total }) => {
      if (lengthComputable && total > 0) onProgress(Math.min(1, loaded / total));
    };
    request.onload = () => {
      if (request.status >= 200 && request.status < 300) resolve(request.response);
      else reject(new Error("Preview request failed: " + request.status));
    };
    request.onerror = request.onabort = () => reject(new Error("Preview transfer interrupted"));
    request.send();
  });
}
