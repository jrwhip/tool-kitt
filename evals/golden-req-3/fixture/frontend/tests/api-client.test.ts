import { describe, expect, it, vi } from "vitest";

import { createApiClient } from "../src/api-client";

describe("createApiClient", () => {
  it("sends requests through the injected fetch against the base URL", async () => {
    const fetchImpl = vi.fn(async (_input: Request) =>
      new Response(JSON.stringify({ status: "ok" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    const client = createApiClient("http://api.test", fetchImpl);

    const { data } = await client.GET("/health");

    expect(data).toEqual({ status: "ok" });
    const request = fetchImpl.mock.calls[0]?.[0];
    expect(request?.url).toBe("http://api.test/health");
  });

  it("builds a client without an injected fetch", () => {
    expect(createApiClient("http://api.test").GET).toBeTypeOf("function");
  });
});
