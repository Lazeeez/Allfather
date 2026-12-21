import { test as base, expect } from "@playwright/test";
import { REPO, serveFixture } from "./fixture.ts";

const test = base.extend<{ guard: void }>({
  guard: [
    async ({ page }, use) => {
      const errors: string[] = [];
      page.on("pageerror", (e) => errors.push(e.message));
      await serveFixture(page);
      await use();
      expect(errors).toEqual([]);
    },
    { auto: true },
  ],
});

test("structured filters, /regex/ queries, call-graph chips, and map call-links work end-to-end", async ({ page }) => {
  await page.goto(`./search?repo=${encodeURIComponent(REPO)}`);
  await expect(page.locator(".repo-pill")).toContainText(REPO);
  await page.locator(".toolbar .switch", { hasText: "Language-model" }).click();

  // Structured filter query shows filter badges and narrows to the exact symbol.
  await page.locator("#demo-query").fill("lang:py sym:load_config");
  await expect(page.locator("#search-app ol.hits .qual").first()).toHaveText("load_config");
  await expect(page.locator(".tokens")).toContainText("lang:py");
  await expect(page.locator(".tokens")).toContainText("sym:load_config");

  // Call-graph neighbor chip lets you jump straight to a callee.
  const calleeBtn = page.locator("#search-app ol.hits > li").first().getByRole("button", { name: "→ parse" });
  await expect(calleeBtn).toBeVisible();
  await calleeBtn.click();
  await expect(page.locator("#demo-query")).toHaveValue("path:pkg/config.py sym:parse");
  await expect(page.locator("#search-app ol.hits .qual").first()).toHaveText("parse");

  // Regex-only query matches exact code without free text.
  await page.locator("#demo-query").fill("/session\\.get/");
  await expect(page.locator("#search-app ol.hits .qual").first()).toHaveText("Client.fetch");

  // RepoMap renders for the loaded repository.
  await page.getByRole("button", { name: "Show the map" }).click();
  await expect(page.locator(".repo-map canvas")).toBeVisible();
});

test("private GitHub PAT sends Bearer auth directly to api.github.com and disables GPU/share links", async ({ page }) => {
  const PRIVATE_REPO = "allfather-e2e/secret-repo";
  const authHeaders: string[] = [];
  let rawHit = false;

  await page.route(`https://api.github.com/repos/${PRIVATE_REPO}/git/trees/**`, (route) => {
    const auth = route.request().headers()["authorization"] ?? "";
    authHeaders.push(auth);
    if (auth !== "Bearer ghp_e2e_secret_123") return route.fulfill({ status: 404, json: {} });
    return route.fulfill({
      json: {
        sha: "secret-tree-1",
        url: `https://api.github.com/repos/${PRIVATE_REPO}/git/trees/secret-tree-1`,
        truncated: false,
        tree: [{ type: "blob", mode: "100644", path: "src/vault.py", size: 80 }],
      },
    });
  });
  await page.route(`https://api.github.com/repos/${PRIVATE_REPO}/contents/**`, (route) => {
    const auth = route.request().headers()["authorization"] ?? "";
    authHeaders.push(auth);
    return route.fulfill({
      body: "def unlock_vault(token):\n    return verify_hmac(token)\n",
      contentType: "text/plain",
    });
  });
  await page.route(`https://raw.githubusercontent.com/${PRIVATE_REPO}/**`, (route) => {
    rawHit = true;
    return route.fulfill({ status: 404, body: "" });
  });

  await page.goto("./search");
  await page.getByRole("button", { name: "Private repo token" }).click();
  await page.getByLabel("GitHub personal access token").fill("ghp_e2e_secret_123");
  await page.locator("#repo-input").fill(PRIVATE_REPO);
  await page.locator(".repo-card button[type=submit]").click();

  await expect(page.locator(".repo-pill")).toContainText(PRIVATE_REPO);
  await expect(page.locator(".repo-summary")).toContainText("Private token: fetched directly from GitHub");
  expect(authHeaders.length).toBeGreaterThanOrEqual(2);
  expect(authHeaders.every((h) => h === "Bearer ghp_e2e_secret_123")).toBe(true);
  expect(rawHit).toBe(false);

  // Private-token repos must not expose the GPU reranker or Copy link controls.
  await expect(page.locator("label.switch", { hasText: "GPU reranker" })).toBeHidden();
  await expect(page.getByRole("button", { name: "Copy link" })).toHaveCount(0);

  await page.locator("#demo-query").fill("unlock_vault fails HMAC verification");
  await expect(page.locator("#search-app ol.hits .qual").first()).toHaveText("unlock_vault");
});

test("polyglot Tier-2 C++/Ruby local folder indexes offline, shows cross-file call links, and flags uncalibrated confidence", async ({ page }) => {
  await page.goto("./search");

  // Upload a polyglot C++ + Ruby folder via the hidden directory input (webkitdirectory fallback).
  const fileInput = page.locator(".repo-card input[type=file]");
  await fileInput.setInputFiles([
    {
      name: "gateway.cpp",
      mimeType: "text/plain",
      buffer: Buffer.from(
        "class ApiGateway {\npublic:\n  bool authorize(int len) {\n    return validateJwt(len);\n  }\n};\n",
      ),
    },
    {
      name: "token.hpp",
      mimeType: "text/plain",
      buffer: Buffer.from("bool validateJwt(int len) {\n  return len > 8;\n}\n"),
    },
    {
      name: "billing.rb",
      mimeType: "text/plain",
      buffer: Buffer.from("class Billing\n  def charge(amount)\n    amount * 1.1\n  end\nend\n"),
    },
  ]);

  await expect(page.locator(".repo-pill")).toContainText("local/");
  await expect(page.locator(".repo-summary")).toContainText("3 files");
  await expect(page.getByRole("button", { name: "Copy link" })).toHaveCount(0);
  await page.locator(".toolbar .switch", { hasText: "Language-model" }).click();

  await page.locator("#demo-query").fill(
    "#0  0x0000 in ApiGateway::authorize (len=0) at gateway.cpp:4\nSegmentation fault inside validateJwt check when token is empty",
  );
  await expect(page.locator("#search-app ol.hits .qual").first()).toHaveText("ApiGateway.authorize");
  await expect(page.locator(".confidence")).toContainText("Rough estimate");

  // Cross-file C++ call edge (gateway.cpp -> token.hpp) enables the Call links overlay in RepoMap.
  await page.getByRole("button", { name: "Show the map" }).click();
  await expect(page.locator(".repo-map canvas")).toBeVisible();
  await expect(page.locator(".repo-map")).toContainText(/call links/i);
});

test("inline client-side diagnostic probe runs on saved candidates and preserves clean export schema", async ({ page }) => {
  await page.goto(`./search?repo=${encodeURIComponent(REPO)}`);
  await expect(page.locator(".repo-pill")).toContainText(REPO);
  await page.locator(".toolbar .switch", { hasText: "Language-model" }).click();

  await page.locator("#demo-query").fill("load_config crashes with KeyError when the settings file is missing");
  await expect(page.locator("#search-app ol.hits .qual").first()).toHaveText("load_config");
  await page.locator("#search-app ol.hits > li").first().getByRole("button", { name: "Add to investigation" }).click();

  const inv = page.locator("section.investigation");
  await inv.getByRole("button", { name: "Quick probe" }).click();
  await inv.getByLabel("Probe type").selectOption("call");
  await inv.locator(".probe-box input[type=text]").fill("parse");
  await inv.locator(".probe-box").getByRole("button", { name: "Run" }).click();
  await expect(inv.locator(".probe-box")).toContainText("1 match");
  await inv.getByRole("button", { name: "Record as check & outcome" }).click();

  await expect(inv.getByLabel("Check to perform")).toHaveValue("Client call-site probe for parse()");
  await expect(inv.getByLabel("Observed outcome")).toHaveValue(/return parse\(fh\.read\(\)\)/);

  // Exported investigation JSON must stay on allfather-investigation-v1 with no raw source text property.
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    inv.getByRole("button", { name: "Export investigation" }).click(),
  ]);
  const stream = await download.createReadStream();
  const chunks: Buffer[] = [];
  for await (const c of stream!) chunks.push(Buffer.from(c));
  const exported = JSON.parse(Buffer.concat(chunks).toString("utf8"));
  expect(exported.schema).toBe("allfather-investigation-v1");
  expect(exported.candidates[0].check).toBe("Client call-site probe for parse()");
  expect("text" in exported.candidates[0]).toBe(false);
});

test("drop-in GitHub issue URL (/owner/repo/issues/N) loads repo and ranks culprit directly", async ({ page }) => {
  await page.route(`https://api.github.com/repos/${REPO}/issues/7`, (route) =>
    route.fulfill({
      json: {
        number: 7,
        title: "load_config crashes with KeyError",
        body: "when the settings file is missing",
        html_url: `https://github.com/${REPO}/issues/7`,
      },
    }),
  );
  await page.goto(`./${REPO}/issues/7`);
  await expect(page.locator(".repo-pill")).toContainText(REPO);
  await page.locator(".toolbar .switch", { hasText: "Language-model" }).click();
  await expect(page.locator("#demo-query")).toHaveValue(/load_config crashes with KeyError/);
  await expect(page.locator("#search-app ol.hits .qual").first()).toHaveText("load_config");
});

test("drop-in GitHub PR URL (/owner/repo/pull/N) displays PR blast radius card", async ({ page }) => {
  await page.route(`https://api.github.com/repos/${REPO}/pulls/42`, (route) =>
    route.fulfill({
      json: {
        number: 42,
        title: "Refactor config loader defaults",
        body: "Updates load_config behavior",
        html_url: `https://github.com/${REPO}/pull/42`,
      },
    }),
  );
  await page.route(`https://api.github.com/repos/${REPO}/pulls/42/files**`, (route) =>
    route.fulfill({
      json: [{ filename: "pkg/config.py", status: "modified", additions: 5, deletions: 2 }],
    }),
  );
  await page.goto(`./${REPO}/pull/42`);
  await expect(page.locator(".repo-pill")).toContainText(REPO);
  const prCard = page.locator("section[aria-label='PR blast radius']");
  await expect(prCard).toBeVisible();
  await expect(prCard).toContainText("Refactor config loader defaults");
  await expect(prCard).toContainText("pkg/config.py");
});
