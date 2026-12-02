import { randomBytes } from "node:crypto";
import { mkdir, readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { expect, test, type Page } from "@playwright/test";

const fixture = "http://127.0.0.1:8830";
const origin = "http://127.0.0.1:3030";
const password = () => `Fixture-${randomBytes(20).toString("hex")}`;
const account = () => ({ name: "Catalog operator", email: `catalog-${randomBytes(6).toString("hex")}@example.com`, password: password() });
type Account = ReturnType<typeof account>;

async function capture(page: Page, filename: string) {
  const dir = process.env.CRAWLMIND_SCREENSHOT_DIR;
  if (!dir) return;
  await mkdir(resolve(dir), { recursive: true });
  await page.screenshot({ path: resolve(dir, filename), animations: "disabled", fullPage: filename === "infrastructure.png" });
}

async function register(page: Page, user: Account) {
  await page.goto("/register");
  await page.getByLabel("Display name").fill(user.name);
  await page.getByLabel("Email", { exact: true }).fill(user.email);
  await page.getByLabel("Password", { exact: true }).fill(user.password);
  await page.getByLabel("Confirm password", { exact: true }).fill(user.password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("status").getByText("Account created", { exact: false })).toBeVisible();
}

async function login(page: Page, user: { email: string; password: string }) {
  await page.goto("/login");
  await page.getByLabel("Email", { exact: true }).fill(user.email);
  await page.getByLabel("Password", { exact: true }).fill(user.password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole("heading", { name: "Workspace overview" })).toBeVisible();
}

async function unsafeHeaders(page: Page) {
  const csrf = (await page.context().cookies()).find((cookie) => cookie.name === "crawlmind_csrf");
  expect(csrf?.value).toBeTruthy();
  return { origin, "x-csrf-token": csrf!.value };
}

async function waitForRun(page: Page, id: string, status: string) {
  await expect.poll(async () => {
    const result = await page.request.get(`/api/v1/runs/${id}`);
    return (await result.json()).status;
  }, { timeout: 40_000, intervals: [350, 750, 1500] }).toBe(status);
}

test("authenticated catalog workflow, schedules, recovery, exports and responsive navigation", async ({ page, request }) => {
  const user = account();
  await expect((await request.post(`${fixture}/__fixture/scene/A_reference`)).ok()).toBeTruthy();
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/login$/);
  await register(page, user);
  await login(page, user);
  await expect(page.getByText("No executions in this period")).toBeVisible();
  await page.getByRole("link", { name: "New scraping job" }).click();
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "Enter a job name" })).toBeVisible();
  await page.getByLabel("Job name").fill("Catalog monitor");
  await page.getByLabel("Starting URL").fill(`${fixture}/__fixture/catalog`);
  await page.getByLabel("Rendering mode").selectOption("http");
  await page.getByLabel("Description").fill("Track stock availability and prices from the controlled catalog.");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Record container", { exact: false }).fill(".product");
  await page.getByLabel("Field name", { exact: true }).fill("title");
  await page.getByLabel("Selector", { exact: true }).fill(".product-name");
  await page.getByLabel("Identity field", { exact: true }).check();
  await page.getByRole("button", { name: "Add field" }).click();
  await page.getByLabel("Field name", { exact: true }).nth(1).fill("price");
  await page.getByLabel("Selector", { exact: true }).nth(1).fill(".product-price");
  await page.getByLabel("Data type", { exact: true }).nth(1).selectOption("number");
  await page.getByLabel("Normalization", { exact: true }).nth(1).selectOption("money");
  await capture(page, "job-creation-wizard.png");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Recovery policy").selectOption("suggest_only");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Create job" }).click();
  await expect(page.getByRole("heading", { name: "Catalog monitor" })).toBeVisible();
  const job = page.url().split("/").at(-1)!;
  await page.getByRole("button", { name: "Run now" }).click();
  await expect(page).toHaveURL(/\/executions\/[\da-f-]+$/i);
  const firstRun = page.url().split("/").at(-1)!;
  await waitForRun(page, firstRun, "succeeded");
  await expect(page.getByText("Succeeded", { exact: true }).first()).toBeVisible();
  await page.goto("/executions");
  await expect(page.getByText(firstRun.slice(0, 8))).toBeVisible();
  await capture(page, "execution-history.png");

  await page.goto(`/data?job=${job}`);
  await expect(page.getByText("Laptop A", { exact: true })).toBeVisible();
  await expect(page.getByText("Laptop B", { exact: true })).toBeVisible();
  await capture(page, "data-explorer.png");
  const exportedJson = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export JSON" }).click();
  const jsonFile = await (await exportedJson).path();
  expect(JSON.parse(await readFile(jsonFile!, "utf8")).metadata.count).toBe(2);
  const exportedCsv = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export CSV" }).click();
  const csvFile = await (await exportedCsv).path();
  expect(await readFile(csvFile!, "utf8")).toContain("Laptop A");

  await page.goto(`/schedules/new?job=${job}`);
  await page.getByLabel("Schedule name").fill("Catalog hourly");
  await page.getByRole("button", { name: "Preview next run" }).click();
  await expect(page.getByText("Following run", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Create schedule" }).click();
  await expect(page.getByRole("heading", { name: "Catalog hourly" })).toBeVisible();
  await page.getByRole("button", { name: "Trigger now" }).click();
  const occurrence = page.getByRole("link", { name: "View run" }).first();
  await expect(occurrence).toBeVisible();
  const scheduledRun = (await occurrence.getAttribute("href"))!.split("/").at(-1)!;
  await waitForRun(page, scheduledRun, "succeeded");
  await page.getByRole("button", { name: "Disable", exact: true }).click();
  await expect(page.getByRole("button", { name: "Enable", exact: true })).toBeVisible();

  await expect((await request.post(`${fixture}/__fixture/scene/B_classes`)).ok()).toBeTruthy();
  await page.goto(`/jobs/${job}`);
  await page.getByRole("button", { name: "Run now" }).click();
  await expect(page).toHaveURL(/\/executions\/[\da-f-]+$/i);
  const failedRun = page.url().split("/").at(-1)!;
  await waitForRun(page, failedRun, "failed");
  let attempt = "";
  await expect.poll(async () => {
    const result = await page.request.get(`/api/v1/recovery-attempts?original_run_id=${failedRun}`);
    const entry = (await result.json()).items[0];
    attempt = entry?.id ?? "";
    return entry?.status;
  }, { timeout: 40_000 }).toBe("awaiting_approval");
  await page.goto("/recovery");
  await expect(page.getByText("Awaiting approval", { exact: true }).last()).toBeVisible();
  await capture(page, "recovery-center.png");
  await page.goto(`/recovery/${attempt}`);
  await expect(page.getByRole("heading", { name: "Selector comparison" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Proposed selectors" })).toBeVisible();
  await expect(page.getByText(".product-name", { exact: true })).toBeVisible();
  await expect(page.getByText(".item", { exact: true })).toBeVisible();
  const comparison = page.locator("section").filter({ has: page.getByRole("heading", { name: "Selector comparison", exact: true }) });
  if (process.env.CRAWLMIND_SCREENSHOT_DIR) {
    await comparison.screenshot({ path: resolve(process.env.CRAWLMIND_SCREENSHOT_DIR, "selector-comparison.png"), animations: "disabled" });
  }
  await page.getByRole("button", { name: "Approve candidate" }).click();
  await expect(page.getByRole("dialog")).toContainText("independent verification");
  await page.getByRole("button", { name: "Confirm", exact: true }).click();
  await expect.poll(async () => (await (await page.request.get(`/api/v1/recovery-attempts/${attempt}`)).json()).status,
    { timeout: 40_000 }).toBe("recovered");
  await expect(page.getByRole("link", { name: "Verification run" })).toBeVisible();
  await page.getByRole("link", { name: "Verification run" }).click();
  await expect(page.getByRole("row", { name: /Laptop A/ })).toContainText("799");
  await expect(page.getByRole("row", { name: /Laptop B/ })).toContainText("899");
  await page.goto(`/jobs/${job}?tab=versions`);
  await expect(page.getByText("Version 2", { exact: true })).toBeVisible();
  await capture(page, "job-details.png");

  await page.goto("/ai");
  await expect(page.getByText("Local inference is disabled for this deployment.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Generate schema", exact: true }).last()).toBeDisabled();
  await capture(page, "ai-playground.png");
  await page.goto("/dashboard");
  await expect(page.getByText("Catalog monitor", { exact: true }).first()).toBeVisible();
  await capture(page, "dashboard.png");
  for (const width of [1920, 1440, 768, 375]) {
    await page.setViewportSize({ width, height: 950 });
    await expect.poll(async () => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
  await page.getByRole("button", { name: "Open navigation" }).click();
  await expect(page.getByRole("dialog").getByRole("link", { name: "Data explorer" })).toBeVisible();
  await page.getByRole("button", { name: "Close" }).click();
  await page.getByRole("button", { name: "Toggle light and dark theme" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await capture(page, "mobile-dark.png");
  await page.getByRole("button", { name: "Toggle light and dark theme" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.locator("summary").click();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await page.goto(`/jobs/${job}`);
  await expect(page).toHaveURL(/\/login$/);
});

test("backend and UI prevent cross-account and administrative access", async ({ page, browser }) => {
  const first = account();
  await register(page, first);
  await login(page, first);
  const saved = await page.request.post("/api/v1/jobs", {
    headers: await unsafeHeaders(page),
    data: { name: "Private first catalog", target_url: `${fixture}/__fixture/catalog`, extraction_schema: { fields: [{ name: "title", selector: "h2" }] } },
  });
  expect(saved.status()).toBe(201);
  const id = (await saved.json()).id;
  const other = await browser.newPage({ baseURL: origin });
  const second = account();
  await register(other, second);
  await login(other, second);
  expect((await other.request.get(`/api/v1/jobs/${id}`)).status()).toBe(404);
  expect((await other.request.get(`/api/v1/records/export?job_id=${id}`)).status()).toBe(404);
  await other.goto(`/jobs/${id}`);
  await expect(other.getByRole("alert").filter({ hasText: "resource was not found" })).toBeVisible();
  await expect(other.getByText("Private first catalog")).toHaveCount(0);
  await other.goto("/infrastructure");
  await expect(other.getByRole("heading", { name: "Administrator access required" })).toBeVisible();
  await expect(other.getByRole("navigation", { name: "Main navigation" }).getByRole("link", { name: "Infrastructure" })).toHaveCount(0);
  expect((await other.request.get("/api/v1/workers")).status()).toBe(403);
  expect((await other.request.post("/api/v1/auth/logout-all", { headers: await unsafeHeaders(other) })).status()).toBe(204);
  await other.goto("/dashboard");
  await expect(other).toHaveURL(/\/login$/);
  await other.close();
});

test("operator account sees live infrastructure and security audit", async ({ page }) => {
  await login(page, {
    email: process.env.CRAWLMIND_E2E_ADMIN_EMAIL!,
    password: process.env.CRAWLMIND_E2E_ADMIN_PASSWORD!,
  });
  await page.goto("/infrastructure");
  await expect(page.getByRole("heading", { name: "Infrastructure" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Broker queues" })).toBeVisible();
  expect((await page.request.get("/api/v1/workers")).status()).toBe(200);
  await capture(page, "infrastructure.png");
  await page.goto("/settings/admin/audit");
  await expect(page.getByRole("heading", { name: "Security audit trail" })).toBeVisible();
});
