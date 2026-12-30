import { afterEach, describe, expect, it, vi } from "vitest";
import { buildCallGraph } from "../src/engine/callgraph.ts";
import { parseBrowserQuery, unitMatchesFilter } from "../src/engine/filters.ts";
import { githubApi } from "../src/engine/github.ts";
import { inlineParsing, loadLocalRepo, type RepoCache } from "../src/engine/repo.ts";
import { forServerUniversal } from "../src/engine/server.ts";
import { chunkUniversal, detectAnyLanguage, extractUniversalMentions, isUniversalTestPath, languageTier, stripCommentsAndStrings } from "../src/engine/universal.ts";
import type { Unit } from "../src/engine/types.ts";

describe("3-tier universal browser language engine", () => {
  it("classifies Tier 1, Tier 2, Tier 3, and skips binaries/lockfiles", () => {
    expect(languageTier("src/app.py")).toBe(1);
    expect(languageTier("src/auth.cpp")).toBe(2);
    expect(languageTier("lib/billing.rb")).toBe(2);
    expect(languageTier("contracts/Vault.sol")).toBe(2);
    expect(languageTier("Dockerfile")).toBe(2);
    expect(languageTier("config/routes.yaml")).toBe(3);
    expect(detectAnyLanguage("package-lock.json")).toBeNull();
    expect(detectAnyLanguage("assets/icon.png")).toBeNull();
    expect(isUniversalTestPath("tests/gateway_test.cpp")).toBe(true);
    expect(isUniversalTestPath("Tests/Billing.cs")).toBe(true);
    expect(isUniversalTestPath("Testing/Parser.cpp")).toBe(true);
    expect(isUniversalTestPath("spec/billing_spec.rb")).toBe(true);
    expect(isUniversalTestPath("test/Vault.t.sol")).toBe(true);
    expect(isUniversalTestPath("src/gateway.cpp")).toBe(false);

    const strippedCpp = stripCommentsAndStrings(["int limit = 1'000'000; // cap", "int mask = 0xFF'AA;"], "cpp");
    expect(strippedCpp[0]).toContain("1'000'000");
    expect(strippedCpp[1]).toContain("0xFF'AA");
  });

  it("extracts structural symbols across C++, C#, Kotlin, Swift, Ruby, PHP, Elixir, Solidity, Vue, and YAML fallback", () => {
    const cpp = chunkUniversal(
      'class Gateway {\npublic:\n  bool authorize(int n) {\n    return validate(n);\n  }\n};\n',
      "src/gateway.cpp",
    );
    expect(cpp.map((c) => c.qualname)).toEqual(["Gateway", "Gateway.authorize"]);

    const rb = chunkUniversal(
      "class Billing\n  def charge(x)\n    apply_tax(x)\n  end\nend\n",
      "lib/billing.rb",
    );
    expect(rb.map((c) => c.qualname)).toEqual(["Billing", "Billing.charge"]);

    const kt = chunkUniversal(
      "class Router {\n  fun dispatch(p: String): Boolean {\n    return true\n  }\n}\n",
      "src/Router.kt",
    );
    expect(kt.map((c) => c.qualname)).toEqual(["Router", "Router.dispatch"]);

    const swift = chunkUniversal(
      "struct Client {\n  func send() -> Bool {\n    return true\n  }\n}\n",
      "Sources/Client.swift",
    );
    expect(swift.map((c) => c.qualname)).toEqual(["Client", "Client.send"]);

    const sol = chunkUniversal(
      "contract Vault {\n  function withdraw(uint x) external {\n    transfer(x);\n  }\n}\n",
      "contracts/Vault.sol",
    );
    expect(sol.map((c) => c.qualname)).toEqual(["Vault", "Vault.withdraw"]);

    const yaml = chunkUniversal("server:\n  port: 8080\n  retry: 3\n", "config.yaml");
    expect(yaml).toHaveLength(1);
    expect(yaml[0].qualname).toBe("block@L1-L3");
  });

  it("loads a polyglot C++ + Ruby + YAML local repo with zero WASM needed, builds call graph, and supports lang: filters", async () => {
    const unusedParser = () => {
      throw new Error("Tier 2/3 files must not load Tree-sitter WASM");
    };
    const loaded = await loadLocalRepo(
      inlineParsing(unusedParser as never),
      "polyglot-app",
      [
        { path: "src/token.hpp", text: "bool validateJwt(int n) {\n  return n > 8;\n}\n", size: 42 },
        { path: "src/gateway.cpp", text: "class Gateway {\n  bool authorize(int n) {\n    return validateJwt(n);\n  }\n};\n", size: 80 },
        { path: "lib/billing.rb", text: "class Billing\n  def fee(x)\n    x\n  end\nend\n", size: 48 },
        { path: "config.yaml", text: "server:\n  port: 8080\n", size: 22 },
        { path: "spec/billing_spec.rb", text: "def test_fee\nend\n", size: 17 },
      ],
      { includeTests: false, universal: true },
    );

    expect(loaded.files).toBe(4);
    expect(loaded.units.map((u) => u.id)).toContain("src/gateway.cpp::Gateway.authorize");
    expect(loaded.units.map((u) => u.id)).toContain("lib/billing.rb::Billing.fee");
    expect(loaded.units.map((u) => u.id)).toContain("config.yaml::block@L1-L2");
    expect(loaded.units.some((u) => u.path === "spec/billing_spec.rb")).toBe(false);

    const cg = buildCallGraph(loaded.units);
    expect(cg.callees("src/gateway.cpp::Gateway.authorize")).toEqual(["src/token.hpp::validateJwt"]);
    expect(cg.fileEdges()).toEqual([["src/gateway.cpp", "src/token.hpp", 1]]);

    const q = parseBrowserQuery("lang:rb sym:fee");
    expect(loaded.units.filter((u) => unitMatchesFilter(u, q)).map((u) => u.id)).toEqual(["lib/billing.rb::Billing.fee"]);

    expect(forServerUniversal(loaded.units.map((u) => u.path))).toBe("cpp");
  });

  it("extracts universal tracebacks for C++/GDB, C#, Ruby, PHP, and generic path:line", () => {
    const gdb = "#0  0x0000 in Gateway::authorize (n=4) at src/gateway.cpp:42\n#1  0x0001 in main () at src/main.cpp:10\n";
    const mCpp = extractUniversalMentions(gdb);
    expect(mCpp.frames).toEqual([["src/main.cpp", "main"], ["src/gateway.cpp", "authorize"]]);
    expect(mCpp.paths).toContain("src/gateway.cpp");

    const cs = "   at App.Billing.ChargeService.Refund(Int32 id) in src/Billing/ChargeService.cs:line 88\n";
    const mCs = extractUniversalMentions(cs);
    expect(mCs.frames).toEqual([["src/Billing/ChargeService.cs", "Refund"]]);

    const rb = "\tfrom lib/billing.rb:19:in `calculate_tax'\n";
    const mRb = extractUniversalMentions(rb);
    expect(mRb.frames).toEqual([["lib/billing.rb", "calculate_tax"]]);

    const php = "#0 app/Auth.php(51): Auth\\Verifier->checkToken()\nFatal error in app/Auth.php on line 51\n";
    const mPhp = extractUniversalMentions(php);
    expect(mPhp.frames.some(([p, fn]) => p === "app/Auth.php" && fn === "checkToken")).toBe(true);
  });

  it("caches unchanged local folders in RepoCache and invalidates on any content edit", async () => {
    const store = new Map<string, Unit[]>();
    const cache: RepoCache = {
      get: async (k) => store.get(k),
      put: async (k, u) => { store.set(k, u); },
    };
    const unusedParser = () => { throw new Error("Tier 2 should not invoke WASM"); };
    const files = [{ path: "src/auth.cpp", text: "bool check(int x) {\n  return x > 1;\n}\n", size: 38 }];

    const first = await loadLocalRepo(inlineParsing(unusedParser as never), "demo", files, { universal: true, cache });
    expect(first.fromCache).toBe(false);

    const second = await loadLocalRepo(inlineParsing(unusedParser as never), "demo", files, { universal: true, cache });
    expect(second.fromCache).toBe(true);
    expect(second.sha).toBe(first.sha);

    // Same byte length, 1-char edit ('1' -> '2') must bust the cache.
    const edited = [{ path: "src/auth.cpp", text: "bool check(int x) {\n  return x > 2;\n}\n", size: 38 }];
    const third = await loadLocalRepo(inlineParsing(unusedParser as never), "demo", edited, { universal: true, cache });
    expect(third.fromCache).toBe(false);
    expect(third.sha).not.toBe(first.sha);
  });

  it("extracts advanced C++ templates/operators/ctors and C# generics/expression-bodied members", () => {
    const cpp = [
      "template <typename Context, typename T>",
      "FMT_CONSTEXPR auto BasicFormatter<Char>::format_value(",
      "    Context& ctx,",
      "    const T& value) noexcept(true) -> decltype(ctx.out()) {",
      "  return ctx.out();",
      "}",
      "class Buffer {",
      "public:",
      "  explicit Buffer(size_t n)",
      "      : size_(n) {",
      "  }",
      "  ~Buffer() {",
      "  }",
      "  friend std::ostream& operator<<(std::ostream& os, const Buffer& b) {",
      "    return os;",
      "  }",
      "};",
    ].join("\n");
    const cppNames = new Set(chunkUniversal(cpp, "include/fmt/format.h").map((u) => u.qualname));
    expect(cppNames.has("BasicFormatter.format_value")).toBe(true);
    expect(cppNames.has("Buffer.Buffer")).toBe(true);
    expect(cppNames.has("Buffer.~Buffer")).toBe(true);
    expect(cppNames.has("Buffer.operator<<")).toBe(true);

    const cs = [
      "public static partial class StringHumanizer",
      "{",
      "    [MethodImpl(MethodImplOptions.AggressiveInlining)]",
      "    public static TTarget MapValue<TSource, TTarget>(",
      "        TSource source,",
      "        bool strict = true)",
      "        where TTarget : class",
      "    {",
      "        return default;",
      "    }",
      "    public static string Humanize(this string input) => input.Trim();",
      "    public bool IsValid { get { return true; } }",
      "    public string Summary => \"ok\";",
      "}",
    ].join("\n");
    const csNames = new Set(chunkUniversal(cs, "src/Humanizer.cs").map((u) => u.qualname));
    expect(csNames.has("StringHumanizer.MapValue")).toBe(true);
    expect(csNames.has("StringHumanizer.Humanize")).toBe(true);
    expect(csNames.has("StringHumanizer.IsValid")).toBe(true);
    expect(csNames.has("StringHumanizer.Summary")).toBe(true);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("sends private PAT directly to api.github.com with Bearer header", async () => {
    const spy = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("{}", { status: 200 }));
    await githubApi("/repos/acme/secret/git/trees/HEAD?recursive=1", "ghp_test_token_123");
    expect(spy).toHaveBeenCalledTimes(1);
    const [url, init] = spy.mock.calls[0];
    expect(url).toBe("https://api.github.com/repos/acme/secret/git/trees/HEAD?recursive=1");
    expect((init?.headers as Record<string, string>).Authorization).toBe("Bearer ghp_test_token_123");
  });
});
