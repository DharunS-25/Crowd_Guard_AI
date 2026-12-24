interface PutBlobOptions {
  url: string;
  headers: Record<string, string>;
  body: Blob;
  signal: AbortSignal;
  onBytes: (loaded: number) => void;
  onWaiting: () => void;
  fetcher?: typeof fetch;
}

interface PutResult {
  status: number;
  etag: string | null;
}

// Bound inactivity per PUT, not total duration. A slow connection can keep
// transferring for as long as it needs while making forward progress.
const WARN_AFTER_MS = 10_000;
const RETRY_AFTER_MS = 30_000;

export async function putBlob(options: PutBlobOptions): Promise<PutResult> {
  const { url, body, headers, signal, onBytes, onWaiting, fetcher } = options;
  signal.throwIfAborted();
  if (fetcher || typeof XMLHttpRequest === "undefined") {
    const send = fetcher ?? globalThis.fetch.bind(globalThis);
    const response = await send(url, { method: "PUT", body, headers, signal });
    return { status: response.status, etag: response.headers.get("ETag") };
  }

  // Fetch does not report browser upload progress. The signed URL and exact
  // required headers stay in memory for this request only.
  return new Promise<PutResult>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    let warning: ReturnType<typeof setTimeout>;
    let timeout: ReturnType<typeof setTimeout>;
    let loaded = 0;
    const cleanup = () => {
      clearTimeout(warning);
      clearTimeout(timeout);
      signal.removeEventListener("abort", abort);
      xhr.upload.onprogress = null;
      xhr.onload = xhr.onerror = xhr.onabort = null;
    };
    const abort = () => {
      cleanup();
      xhr.abort();
      reject(signal.reason ?? new Error("Upload stopped making progress."));
    };
    const resetTimers = () => {
      clearTimeout(warning);
      clearTimeout(timeout);
      warning = setTimeout(onWaiting, WARN_AFTER_MS);
      timeout = setTimeout(abort, RETRY_AFTER_MS);
    };
    xhr.open("PUT", url);
    for (const [name, value] of Object.entries(headers)) xhr.setRequestHeader(name, value);
    xhr.upload.onprogress = (event) => {
      if (event.loaded <= loaded) return;
      loaded = Math.min(body.size, event.loaded);
      resetTimers();
      onBytes(loaded);
    };
    xhr.onload = () => {
      cleanup();
      resolve({ status: xhr.status, etag: xhr.getResponseHeader("ETag") });
    };
    xhr.onerror = xhr.onabort = () => {
      cleanup();
      reject(new Error("Storage connection interrupted."));
    };
    signal.addEventListener("abort", abort, { once: true });
    resetTimers();
    try {
      xhr.send(body);
    } catch {
      cleanup();
      reject(new Error("Could not start the storage transfer."));
    }
  });
}
