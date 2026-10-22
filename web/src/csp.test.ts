import { describe, expect, it } from "vitest";
import { apiOrigin, buildCsp } from "../csp";

describe("content security policy", () => {
  it("allows only the page itself and the configured API origin to be contacted", () => {
    const csp = buildCsp("https://carprice-api.onrender.com/some/path?x=1");
    expect(csp).toContain("connect-src 'self' https://carprice-api.onrender.com;");
    expect(csp).not.toContain("/some/path");
  });

  it("without an API URL only same-origin requests are allowed", () => {
    expect(buildCsp(undefined)).toContain("connect-src 'self';");
    expect(buildCsp("")).toContain("connect-src 'self';");
  });

  it("refuses to trust plain-http remote hosts or garbage", () => {
    expect(apiOrigin("http://evil.example")).toBeNull();
    expect(apiOrigin("javascript:alert(1)")).toBeNull();
    expect(apiOrigin("not a url")).toBeNull();
    expect(apiOrigin("http://localhost:8000")).toBe("http://localhost:8000");
    expect(buildCsp("http://evil.example")).toContain("connect-src 'self';");
  });

  it("denies everything else by default and never permits inline code or eval", () => {
    const csp = buildCsp("https://api.example.com");
    expect(csp).toMatch(/^default-src 'none';/);
    for (const forbidden of ["unsafe-inline", "unsafe-eval", "*", "data: ", "http:"]) {
      expect(csp.replace("img-src 'self' data:", "")).not.toContain(forbidden);
    }
    for (const required of ["script-src 'self'", "object-src 'none'", "base-uri 'none'", "form-action 'none'"]) {
      expect(csp).toContain(required);
    }
  });
});
