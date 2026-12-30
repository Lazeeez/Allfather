import { describe, expect, it } from "vitest";
import { extractTraceback } from "../src/lib/traceback.ts";

describe("extractTraceback", () => {
  it("extracts Python error type and stack frames while ignoring site-packages", () => {
    const tb = `
Traceback (most recent call last):
  File "/usr/lib/python3.12/site-packages/urllib3/pool.py", line 12, in send
  File "src/client/sessions.py", line 241, in rebuild_auth
    self.headers.pop("Authorization")
KeyError: 'Authorization'
`;
    const res = extractTraceback(tb);
    expect(res.errorType).toBe("KeyError");
    expect(res.frames).toHaveLength(1);
    expect(res.frames[0]).toMatchObject({
      file: "src/client/sessions.py",
      basename: "sessions.py",
      line: 241,
      symbol: "rebuild_auth",
      language: "python",
    });
  });

  it("extracts JS/TS, Go, Java, Rust, and C++ GDB frames", () => {
    const js = `TypeError: Cannot read properties of undefined\n    at matchRoute (src/router.ts:88:12)\n    at node_modules/express/index.js:12:4`;
    expect(extractTraceback(js)).toMatchObject({
      errorType: "TypeError",
      frames: [{ basename: "router.ts", line: 88, symbol: "matchRoute" }],
    });

    const go = `panic: runtime error: invalid memory address\ngithub.com/acme/app/server.FsStream(0xc0001)\n\t/app/server/handles/fsup.go:88 +0x120`;
    expect(extractTraceback(go).frames[0]).toMatchObject({
      basename: "fsup.go",
      line: 88,
      language: "go",
    });

    const java = `java.lang.NullPointerException: missing key\n\tat com.google.gson.Gson.toJson(Gson.java:654)`;
    expect(extractTraceback(java)).toMatchObject({
      errorType: "NullPointerException",
      frames: [{ basename: "Gson.java", line: 654, symbol: "Gson.toJson" }],
    });

    const cpp = `#0  0x00005555 in Parser::parseExpr (this=0x0) at src/parser.cpp:192`;
    expect(extractTraceback(cpp).frames[0]).toMatchObject({
      basename: "parser.cpp",
      line: 192,
      symbol: "Parser::parseExpr",
    });

    const csharpWin = `System.InvalidOperationException: failed\r\n   at App.Billing.ChargeService.Refund(Int32 id) in C:\\Users\\dev\\src\\Billing\\ChargeService.cs:line 88`;
    expect(extractTraceback(csharpWin)).toMatchObject({
      errorType: "InvalidOperationException",
      frames: [
        {
          file: "C:/Users/dev/src/Billing/ChargeService.cs",
          basename: "ChargeService.cs",
          line: 88,
          symbol: "ChargeService.Refund",
          language: "csharp",
        },
      ],
    });
  });

  it("returns empty summary for plain prose without tracebacks", () => {
    const res = extractTraceback("redirect drops Authorization header when switching hosts");
    expect(res.errorType).toBeNull();
    expect(res.frames).toHaveLength(0);
  });
});
