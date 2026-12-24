import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  cancelUpload,
  uploadVideo,
  type PartUrlRequestItem,
  type UploadApi,
  type UploadProgress,
  type UploadSessionRef,
} from "./upload";

const CHECKSUM_A = "A".repeat(43) + "=";
const CHECKSUM_B = "B".repeat(43) + "=";

function memoryStorage() {
  const entries = new Map<string, string>();
  return {
    entries,
    getItem: (key: string) => entries.get(key) ?? null,
    setItem: (key: string, value: string) => entries.set(key, value),
    removeItem: (key: string) => entries.delete(key),
  };
}

function onePartApi(): UploadApi {
  return {
    createUpload: vi.fn<UploadApi["createUpload"]>(async () => ({
      upload_id: "up_app_1",
      analysis_id: "an_1",
      strategy: "single",
      part_size: 4,
      part_count: 1,
      max_concurrency: 1,
      expires_at: "2026-11-27T10:00:00Z",
    })),
    getUpload: vi.fn(),
    getPartUrls: vi.fn(async (_id: string, parts: PartUrlRequestItem[]) => ({
      parts: parts.map(({ part_number }) => ({
        part_number,
        url: `https://signed.example/upload?part=${part_number}&secret=must-not-persist`,
        expires_at: "2026-11-27T10:00:00Z",
        required_headers: { "x-amz-checksum-sha256": CHECKSUM_A },
      })),
    })),
    completeUpload: vi.fn<UploadApi["completeUpload"]>(async (uploadId) => ({
      upload_id: uploadId,
      analysis_id: "an_1",
      state: "uploaded",
      analysis_status: "validating",
    })),
    abortUpload: vi.fn(async () => undefined),
  };
}

describe("browser upload progress and recovery", () => {
  class Request {
    upload = { onprogress: null as null | ((event: { loaded: number }) => void) };
    status = 200;
    open = vi.fn();
    setRequestHeader = vi.fn();
    getResponseHeader = vi.fn(() => '"etag"');
    abort = vi.fn();
    onload: (() => void) | null = null;
    send = () => requests.push(this);
    progress(loaded: number) { this.upload.onprogress?.({ loaded }); }
  }
  const requests: Request[] = [];
  beforeEach(() => {
    requests.length = 0;
    vi.useFakeTimers();
    vi.stubGlobal("XMLHttpRequest", Request);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });
  function start(multipart = false) {
    const api = onePartApi();
    if (multipart) vi.mocked(api.createUpload).mockResolvedValue({
      upload_id: "up_app_1", analysis_id: "an_1", strategy: "multipart", part_size: 2,
      part_count: 2, max_concurrency: 2, expires_at: "2026-11-27T10:00:00Z",
    });
    const storage = memoryStorage();
    const controller = new AbortController();
    const progress: UploadProgress[] = [];
    const result = uploadVideo({
      api, storage, file: new File(["clip"], "venue.mp4"), signal: controller.signal,
      hashBlob: async () => CHECKSUM_A, sleep: async () => undefined,
      onProgress: update => progress.push(update),
    });
    return { api, storage, controller, result, progress };
  }

  it("counts bytes before confirmation and lets a slow transfer run past 30 seconds", async () => {
    const { api, result, progress } = start();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(progress.at(-1)?.waitingPart).toBe(1);
    requests[0].progress(2);
    expect(progress.at(-1)).toMatchObject({ bytesUploaded: 2, completedParts: 0, waitingPart: undefined });
    await vi.advanceTimersByTimeAsync(20_000);
    requests[0].progress(4);
    expect(progress.at(-1)).toMatchObject({ bytesUploaded: 4, completedParts: 0 });
    expect(api.completeUpload).not.toHaveBeenCalled();
    requests[0].onload?.();
    await result;
    expect(progress.at(-1)).toMatchObject({ bytesUploaded: 4, completedParts: 1 });
    expect(requests[0].abort).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("renews only a stalled PUT and removes its unconfirmed bytes before retransmission", async () => {
    const { api, result, progress } = start(true);
    await vi.advanceTimersByTimeAsync(0);
    requests[0].progress(2);
    requests[1].progress(1);
    expect(progress.at(-1)?.bytesUploaded).toBe(3);
    requests[0].onload?.();
    await vi.advanceTimersByTimeAsync(30_000);
    expect(requests[1].abort).toHaveBeenCalledOnce();
    expect(progress.at(-1)).toMatchObject({ bytesUploaded: 2, completedParts: 1, retryingPart: 2 });
    expect(vi.mocked(api.getPartUrls).mock.calls.map(([, parts]) => parts[0].part_number)).toEqual([1, 2, 2]);
    requests[2].progress(2);
    requests[2].onload?.();
    await result;
    expect(progress.at(-1)).toMatchObject({ bytesUploaded: 4, completedParts: 2 });
    expect(vi.getTimerCount()).toBe(0);
  });

  it("stops after four idle attempts and keeps the session available for resume", async () => {
    const { api, storage, result } = start();
    const failure = expect(result).rejects.toThrow("Check the connection and resume");
    await vi.advanceTimersByTimeAsync(120_000);
    await failure;
    expect(requests).toHaveLength(4);
    expect(storage.getItem("crowdguard:active-upload")).toContain("up_app_1");
    expect(api.completeUpload).not.toHaveBeenCalled();
  });

  it("pauses all PUTs without deleting the session or starting retries", async () => {
    const { api, storage, controller, result } = start(true);
    await vi.advanceTimersByTimeAsync(0);
    controller.abort("pause");
    await expect(result).rejects.toMatchObject({ name: "AbortError" });
    expect(requests).toHaveLength(2);
    for (const xhr of requests) expect(xhr.abort).toHaveBeenCalledOnce();
    expect(vi.getTimerCount()).toBe(0);
    expect(storage.getItem("crowdguard:active-upload")).toContain("up_app_1");
    expect(api.abortUpload).not.toHaveBeenCalled();
    expect(api.completeUpload).not.toHaveBeenCalled();
  });
});

describe("video upload orchestration", () => {
  it("calls the default fetch with the global receiver", async () => {
    const api = onePartApi();
    const originalFetch = globalThis.fetch;
    const fetchMock = vi.fn(function (this: unknown): Promise<Response> {
      if (this !== globalThis) throw new TypeError("Illegal invocation");
      return Promise.resolve(new Response(null, { status: 200, headers: { ETag: '"etag-1"' } }));
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    try {
      await expect(uploadVideo({
        file: new File(["clip"], "venue.mp4", { type: "video/mp4" }),
        api,
        storage: memoryStorage(),
        hashBlob: async () => CHECKSUM_A,
        sleep: async () => undefined,
        random: () => 0,
      })).resolves.toMatchObject({ analysis_id: "an_1" });
      expect(fetchMock).toHaveBeenCalledTimes(1);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("uploads a small file and completes it with the whole-file checksum", async () => {
    const api = onePartApi();
    const storage = memoryStorage();
    const put = vi.fn(async () => new Response(null, { status: 200, headers: { ETag: '"etag-1"' } }));
    const file = new File(["clip"], "venue.mp4", { type: "video/mp4" });

    const result = await uploadVideo({
      file,
      api,
      fetcher: put as unknown as typeof fetch,
      storage,
      hashBlob: async () => CHECKSUM_A,
      sleep: async () => undefined,
      random: () => 0,
    });

    expect(result.analysis_id).toBe("an_1");
    expect(api.completeUpload).toHaveBeenCalledWith("up_app_1", { checksum_sha256: CHECKSUM_A }, expect.any(String));
    expect(put).toHaveBeenCalledTimes(1);
    expect(storage.getItem("crowdguard:active-upload")).toBeNull();
    expect(storage.getItem("crowdguard:active-analysis")).toBe("an_1");
  });

  it("limits concurrent parts and retries only a failed part", async () => {
    const api = onePartApi();
    api.createUpload = vi.fn<UploadApi["createUpload"]>(async () => ({
      upload_id: "up_multi",
      analysis_id: "an_multi",
      strategy: "multipart",
      part_size: 2,
      part_count: 3,
      max_concurrency: 3,
      expires_at: "2026-11-27T10:00:00Z",
    }));
    let active = 0;
    let peak = 0;
    const attempts = new Map<number, number>();
    const fetcher = vi.fn(async (input: RequestInfo | URL) => {
      const part = Number(new URL(String(input)).searchParams.get("part"));
      active += 1;
      peak = Math.max(peak, active);
      await Promise.resolve();
      const attempt = (attempts.get(part) ?? 0) + 1;
      attempts.set(part, attempt);
      active -= 1;
      if (part === 2 && attempt === 1) return new Response("temporary", { status: 503 });
      return new Response(null, { status: 200, headers: { ETag: `"etag-${part}"` } });
    });

    await uploadVideo({
      file: new File(["abcdef"], "crowd.mp4", { type: "video/mp4" }),
      api,
      fetcher: fetcher as typeof fetch,
      storage: memoryStorage(),
      hashBlob: async (blob) => (blob.size === 2 ? CHECKSUM_A : CHECKSUM_B),
      sleep: async () => undefined,
      random: () => 0,
    });

    expect(peak).toBeLessThanOrEqual(3);
    expect(attempts).toEqual(new Map([[1, 1], [2, 2], [3, 1]]));
    const requested = vi.mocked(api.getPartUrls).mock.calls.flatMap(([, parts]) => parts.map((part) => part.part_number));
    expect(requested.filter((part) => part === 2)).toHaveLength(2);
    expect(requested.filter((part) => part === 1)).toHaveLength(1);
    expect(requested.filter((part) => part === 3)).toHaveLength(1);
  });

  it("renews a forbidden URL for the affected part only", async () => {
    const api = onePartApi();
    api.createUpload = vi.fn<UploadApi["createUpload"]>(async () => ({
      upload_id: "up_multi",
      analysis_id: "an_multi",
      strategy: "multipart",
      part_size: 2,
      part_count: 2,
      max_concurrency: 2,
      expires_at: "2026-11-27T10:00:00Z",
    }));
    let partTwoAttempts = 0;
    const fetcher = vi.fn(async (input: RequestInfo | URL) => {
      const part = Number(new URL(String(input)).searchParams.get("part"));
      if (part === 2 && partTwoAttempts++ === 0) return new Response("expired", { status: 403 });
      return new Response(null, { status: 200, headers: { ETag: `"etag-${part}"` } });
    });

    await uploadVideo({
      file: new File(["abcd"], "crowd.mp4", { type: "video/mp4" }),
      api,
      fetcher: fetcher as typeof fetch,
      storage: memoryStorage(),
      hashBlob: async () => CHECKSUM_A,
      sleep: async () => undefined,
      random: () => 0,
    });

    const requested = vi.mocked(api.getPartUrls).mock.calls.flatMap(([, parts]) => parts.map((part) => part.part_number));
    expect(requested.filter((part) => part === 1)).toHaveLength(1);
    expect(requested.filter((part) => part === 2)).toHaveLength(2);
  });

  it("rejects a resumed different file before making any PUT", async () => {
    const api = onePartApi();
    api.createUpload = vi.fn<UploadApi["createUpload"]>();
    api.getUpload = vi.fn<UploadApi["getUpload"]>(async () => ({
      upload_id: "up_resume",
      analysis_id: "an_resume",
      state: "uploading",
      strategy: "multipart",
      part_size: 2,
      part_count: 2,
      expires_at: "2026-11-27T10:00:00Z",
      parts: [{ part_number: 1, size_bytes: 2, etag: '"etag-1"', checksum_sha256: CHECKSUM_A }],
    }));
    const put = vi.fn();

    await expect(uploadVideo({
      file: new File(["wxyz"], "other.mp4", { type: "video/mp4" }),
      api,
      resume: { upload_id: "up_resume", analysis_id: "an_resume" },
      fetcher: put as unknown as typeof fetch,
      storage: memoryStorage(),
      hashBlob: async () => CHECKSUM_B,
      sleep: async () => undefined,
      random: () => 0,
    })).rejects.toThrow(/different.*file/i);

    expect(put).not.toHaveBeenCalled();
    expect(api.completeUpload).not.toHaveBeenCalled();
  });

  it.each(["aborted", "expired", "failed"] as const)(
    "starts a fresh upload when the saved session is %s",
    async (state) => {
      const api = onePartApi();
      api.getUpload = vi.fn<UploadApi["getUpload"]>(async () => ({
        upload_id: "up_stale",
        analysis_id: "an_stale",
        state,
        strategy: "single",
        part_size: 4,
        part_count: 1,
        expires_at: "2026-11-27T10:00:00Z",
        parts: [],
      }));
      const storage = memoryStorage();
      const staleRef = { upload_id: "up_stale", analysis_id: "an_stale" };
      storage.setItem("crowdguard:active-upload", JSON.stringify(staleRef));
      const put = vi.fn(async () => new Response(null, { status: 200, headers: { ETag: '"etag-1"' } }));

      const result = await uploadVideo({
        file: new File(["clip"], "venue.mp4", { type: "video/mp4" }),
        api,
        resume: staleRef,
        storage,
        fetcher: put as unknown as typeof fetch,
        hashBlob: async () => CHECKSUM_A,
        sleep: async () => undefined,
        random: () => 0,
      });

      expect(result.analysis_id).toBe("an_1");
      expect(api.getUpload).toHaveBeenCalledWith("up_stale");
      expect(api.createUpload).toHaveBeenCalledOnce();
      expect(api.getPartUrls).toHaveBeenCalledWith("up_app_1", expect.any(Array));
      expect(put).toHaveBeenCalledOnce();
      expect(storage.getItem("crowdguard:active-upload")).toBeNull();
    },
  );

  it("never persists presigned URLs and aborts the upload on explicit cancel", async () => {
    const api = onePartApi();
    const storage = memoryStorage();
    const reference: UploadSessionRef = { upload_id: "up_saved", analysis_id: "an_saved" };
    const controller = new AbortController();

    await cancelUpload(api, reference, controller, storage);

    expect(controller.signal.aborted).toBe(true);
    expect(api.abortUpload).toHaveBeenCalledWith("up_saved");
    expect([...storage.entries.values()].join(" ")).not.toContain("https://");
  });
});
