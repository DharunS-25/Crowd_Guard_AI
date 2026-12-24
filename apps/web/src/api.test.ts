import { describe, expect, it, vi } from "vitest";

import { createApi } from "./api";

describe("web API transport", () => {
  it("calls the browser fetch with the global receiver", async () => {
    const originalFetch = globalThis.fetch;
    const fetchMock = vi.fn(function (this: unknown): Promise<Response> {
      if (this !== globalThis) throw new TypeError("Illegal invocation");
      return Promise.resolve(new Response(JSON.stringify({
        upload_id: "up-test",
        analysis_id: "an-test",
        strategy: "single",
        part_size: 4,
        part_count: 1,
        max_concurrency: 1,
        checksum_algorithm: "SHA256",
        expires_at: "2026-11-27T10:00:00Z",
      }), { status: 201, headers: { "content-type": "application/json" } }));
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    try {
      const api = createApi("http://api.example");
      const result = await api.createUpload({
        display_name: "venue.mp4",
        size_bytes: 4,
        content_type: "video/mp4",
        authorization_attested: true,
      }, "idempotency-test");

      expect(result.analysis_id).toBe("an-test");
      expect(fetchMock).toHaveBeenCalledTimes(1);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("requests a filtered, paginated analysis list", async () => {
    const originalFetch = globalThis.fetch;
    const fetchMock = vi.fn(function (this: unknown, _input: RequestInfo | URL): Promise<Response> {
      if (this !== globalThis) throw new TypeError("Illegal invocation");
      return Promise.resolve(new Response("[]", { status: 200, headers: { "content-type": "application/json" } }));
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    try {
      const api = createApi("http://api.example");
      await expect(api.listAnalyses({ status: "ready", limit: 20, offset: 40 })).resolves.toEqual([]);

      expect(String(fetchMock.mock.calls[0]?.[0])).toBe("http://api.example/api/v1/analyses?status=ready&limit=20&offset=40");
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
