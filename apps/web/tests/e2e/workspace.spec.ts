import { randomBytes } from "node:crypto";
import { mkdir, readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { expect, test, type Page } from "@playwright/test";

const fixture = `http://127.0.0.1:${process.env.CRAWLMIND_E2E_FIXTURE_PORT || "8830"}`;
const origin = `http://127.0.0.1:${process.env.CRAWLMIND_WEB_PORT || "3030"}`;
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

function catalogJobData(name: string, hybrid = false) {
  return {
    name, target_url: `${fixture}/__fixture/catalog`,
    configuration: {
      render_mode: "http", identity_fields: ["title"],
      field_formats: { price: "money" }, requests_per_second: 30,
      ...(hybrid ? { extraction_strategy: "hybrid", ai_fields: ["price"], ai_allow_fallback: false } : { record_container: ".product" }),
    },
    extraction_schema: { fields: [
      { name: "title", selector: ".product-name" },
      { name: "price", selector: ".product-price", value_type: "number" },
    ] },
  };
}

async function catalogJob(page: Page, name: string) {
  const response = await page.request.post("/api/v1/jobs", {
    headers: await unsafeHeaders(page),
    data: catalogJobData(name),
  });
  expect(response.status(), await response.text()).toBe(201);
  return (await response.json()).id as string;
}

async function waitForWorkflow(page: Page, id: string, status: string) {
  await expect.poll(async () => {
    const response = await page.request.get(`/api/v1/workflow-runs/${id}`);
    return (await response.json()).status;
  }, { timeout: 45_000, intervals: [250, 500, 1000] }).toBe(status);
}

async function connectSteps(page: Page, from: string, to: string) {
  await page.getByRole("button", { name: /fit view/i }).click();
  const source = page.locator(".react-flow__node").filter({ hasText: from }).locator(".react-flow__handle.source");
  const target = page.locator(".react-flow__node").filter({ hasText: to }).locator(".react-flow__handle.target");
  await expect(source).toBeInViewport();
  await expect(target).toBeInViewport();
  await source.hover();
  await page.mouse.down();
  await target.hover();
  await target.hover();
  await page.mouse.up();
}

test("visual workflow editor saves, executes and downloads a real CSV artifact", async ({ page, request }) => {
  await expect((await request.post(`${fixture}/__fixture/scene/A_reference`)).ok()).toBeTruthy();
  const user = account();
  await register(page, user);
  await login(page, user);
  const jobId = await catalogJob(page, "Catalog CSV job");
  await page.getByRole("link", { name: "Workflows", exact: true }).click();
  await page.getByRole("link", { name: "New workflow" }).click();
  await page.getByLabel("Workflow name", { exact: true }).fill("Catalog CSV pipeline");
  await page.getByRole("button", { name: "Scrape job", exact: true }).click();
  await page.getByLabel("Job id", { exact: true }).selectOption(jobId);
  await page.getByRole("button", { name: "Validate records", exact: true }).click();
  const checks = page.getByLabel("Checks", { exact: true });
  await checks.fill('[{"field":"title","value_type":"string"}]');
  await checks.blur();
  await page.getByRole("button", { name: "CSV output", exact: true }).click();
  await page.getByRole("button", { name: "Validate", exact: true }).click();
  await expect(page.getByRole("alert").filter({ hasText: "every execution node must connect" })).toBeVisible();
  await connectSteps(page, "Manual start", "Scrape job");
  await connectSteps(page, "Scrape job", "Validate records");
  await connectSteps(page, "Validate records", "CSV output");
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await page.getByRole("button", { name: "Redo", exact: true }).click();
  await page.getByRole("button", { name: "Validate", exact: true }).click();
  await expect(page.getByText("Graph valid · 4 steps")).toBeVisible();
  await page.getByRole("button", { name: "Save workflow" }).click();
  await expect(page).toHaveURL(/\/workflows\/[0-9a-f-]+\/edit$/);
  await expect(page.getByLabel("Workflow name", { exact: true })).toHaveValue("Catalog CSV pipeline");
  await page.getByRole("button", { name: /fit view/i }).click();
  await expect(page.locator(".react-flow__minimap-node")).toHaveCount(4);
  await capture(page, "workflow-builder.png");
  await page.locator(".react-flow__node").filter({ hasText: "Validate records" }).click();
  await expect(page.getByLabel("Checks", { exact: true })).toHaveValue(/title/);
  await capture(page, "workflow-node-configuration.png");
  await page.getByRole("button", { name: "Execute", exact: true }).click();
  await expect(page).toHaveURL(/\/workflow-runs\/[0-9a-f-]+$/);
  const run = page.url().split("/").at(-1)!;
  await waitForWorkflow(page, run, "succeeded");
  await expect(page.locator(".workflow-node[data-state='succeeded']")).toHaveCount(4);
  await expect(page.locator(".react-flow__minimap-node")).toHaveCount(4);
  await page.locator(".react-flow__node").filter({ hasText: "CSV output" }).click();
  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download output" }).click();
  const download = await downloadPromise;
  expect(await readFile((await download.path())!, "utf8")).toContain("Laptop A");
  await capture(page, "workflow-execution-graph.png");
  const runData = await (await page.request.get(`/api/v1/workflow-runs/${run}`)).json();
  const paused = await request.post(`${fixture}/__fixture/workflow-dispatch/pause`);
  expect((await paused.json()).paused).toBe(true);
  const next = await page.request.post(`/api/v1/workflows/${runData.workflow_id}/execute`, {
    headers: await unsafeHeaders(page),
  });
  expect(next.status()).toBe(202);
  const retry = (await next.json()).id;
  const interrupted = await request.post(`${fixture}/__fixture/workflow-runs/${retry}/interrupt`);
  expect((await interrupted.json()).interrupted).toBe(true);
  await page.goto(`/workflow-runs/${retry}`);
  await waitForWorkflow(page, retry, "succeeded");
  const steps = await (await page.request.get(`/api/v1/workflow-runs/${retry}/nodes`)).json();
  expect(steps).toEqual(expect.arrayContaining([expect.objectContaining({ node_type: "manual_trigger", attempt_count: 2 })]));
  expect(steps.filter((step: { node_type: string; linked_scraping_run_id: string }) => step.node_type === "scrape_job" && step.linked_scraping_run_id)).toHaveLength(1);
  await expect(page.getByRole("cell", { name: "Node retrying", exact: true })).toBeVisible();
});

test("scheduled price monitoring branches, records changes, and retries an isolated webhook", async ({ page, request, browser }) => {
  await expect((await request.post(`${fixture}/__fixture/scene/A_reference`)).ok()).toBeTruthy();
  const user = { ...account(), name: "Workflow operator" };
  await register(page, user);
  await login(page, user);
  const job = await catalogJob(page, "Product price catalog");
  await page.goto("/workflow-templates");
  await expect(page.getByRole("heading", { name: "AI-enhanced extraction" })).toBeVisible();
  await capture(page, "workflow-template-library.png");
  const card = page.locator("article").filter({ hasText: "E-commerce price monitor" });
  await card.getByLabel("Scraping job", { exact: true }).selectOption(job);
  await card.getByRole("button", { name: "Use template" }).click();
  await expect(page).toHaveURL(/\/workflows\/[0-9a-f-]+\/edit$/);
  const workflow = page.url().split("/").at(-2)!;
  await page.getByLabel("Allow execution").check();
  await page.getByRole("button", { name: "Save workflow" }).click();
  await expect(page.getByText(/Revision 2/)).toBeVisible();
  expect((await (await request.post(`${fixture}/__fixture/workflows/${workflow}/due`)).json()).ready).toBe(true);
  const workflowPath = `/api/v1/workflows/${workflow}`;
  let baseline = "";
  await expect.poll(async () => {
    const response = await page.request.get(`${workflowPath}/occurrences`);
    baseline = (await response.json())[0]?.run_id;
    return baseline;
  }).toMatch(/^[0-9a-f-]+$/);
  await waitForWorkflow(page, baseline, "succeeded");
  await page.goto(`/workflow-runs/${baseline}`);
  await page.locator(".react-flow__node").filter({ hasText: "No change report" }).click();
  const jsonDownload = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download output" }).click();
  const jsonArtifact = await jsonDownload;
  expect(jsonArtifact.suggestedFilename()).toMatch(/\.json$/);
  expect(JSON.parse(await readFile((await jsonArtifact.path())!, "utf8"))).toEqual({
    metadata: { count: 0 }, records: [],
  });
  await expect((await request.post(`${fixture}/__fixture/scene/price_changed`)).ok()).toBeTruthy();
  await page.goto(`/workflows/${workflow}/edit`);
  await page.getByRole("button", { name: "Execute", exact: true }).click();
  await expect(page).toHaveURL(/\/workflow-runs\/[0-9a-f-]+$/);
  const changed = page.url().split("/").at(-1)!;
  await waitForWorkflow(page, changed, "succeeded");
  const nodes = (await (await page.request.get(`/api/v1/workflow-runs/${changed}/nodes`)).json()) as { node_id: string; status: string }[];
  expect(nodes.find((node) => node.node_id === "node-5")?.status).toBe("succeeded");
  expect(nodes.find((node) => node.node_id === "node-6")?.status).toBe("skipped");
  await expect(page.locator(".workflow-node[data-state='skipped']")).toHaveCount(1);
  await capture(page, "workflow-conditional.png");
  await page.goto(`/monitoring/${job}`);
  await expect(page.getByRole("heading", { name: "Product price catalog" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "679", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "price", exact: true }).click();
  await expect(page.getByLabel("price over time")).toBeVisible();
  await expect(page.getByRole("cell", { name: /^Laptop A: 799 to 679/ })).toBeVisible();
  await capture(page, "workflow-change-monitoring.png");

  await page.goto("/notifications");
  await expect(page.getByText(/Laptop A.*679/)).toBeVisible();
  await page.getByRole("button", { name: "Add channel" }).click();
  await page.getByLabel("Channel name", { exact: true }).fill("Local delivery fixture");
  await page.getByLabel("Provider", { exact: true }).selectOption("webhook");
  await page.getByLabel("Approved HTTPS URL", { exact: true }).fill("https://example.com/fixture");
  await page.getByLabel("Bearer token", { exact: true }).fill("screenshot-fixture-placeholder");
  await page.getByRole("button", { name: "Save channel" }).click();
  await expect(page.getByRole("cell", { name: "Local delivery fixture" })).toBeVisible();
  const channels = await page.request.get("/api/v1/notification-channels");
  expect(await channels.text()).not.toContain("screenshot-fixture-placeholder");
  const channel = (await channels.json())[0].id as string;
  expect((await (await request.post(`${fixture}/__fixture/channels/${channel}/local`)).json()).ready).toBe(true);
  await page.getByRole("button", { name: "Send test", exact: true }).click();
  await page.getByRole("button", { name: "Confirm", exact: true }).click();
  await expect(page.getByRole("row").filter({ hasText: "CrawlMind test notification" }).getByText("Delivered", { exact: true })).toBeVisible({ timeout: 20_000 });
  const deliveries = await (await request.get(`${fixture}/__fixture/deliveries`)).json();
  expect(deliveries).toHaveLength(2);
  expect(deliveries[0].identity).toBe(deliveries[1].identity);
  await capture(page, "workflow-notification-history.png");

  const second = await browser.newContext({ baseURL: origin });
  try {
    const other = await second.newPage();
    const stranger = account();
    await register(other, stranger);
    await login(other, stranger);
    expect((await other.request.get(workflowPath)).status()).toBe(404);
    expect((await other.request.get(`/api/v1/workflow-runs/${changed}/nodes`)).status()).toBe(404);
    await other.goto(`/workflows/${workflow}`);
    await expect(other.getByRole("alert").filter({ hasText: "workflow was not found" })).toBeVisible();
    await expect(other.getByText("E-commerce price monitor")).toHaveCount(0);
  } finally {
    await second.close();
  }
  const hybridJob = { headers: await unsafeHeaders(page), data: catalogJobData("Hybrid extraction fixture", true) };
  const refused = await page.request.post("/api/v1/jobs", hybridJob);
  expect(refused.status()).toBe(422);
  expect(await refused.json()).toMatchObject({ error: { message: "local AI is disabled" } });
  const seeded = await page.request.post("/api/v1/__fixture/existing-hybrid-job", hybridJob);
  expect(seeded.status(), await seeded.text()).toBe(201);
  const hybrid = (await seeded.json()).id as string;
  const definition = await page.request.post("/api/v1/workflow-templates/hybrid-extraction/instantiate", {
    headers: await unsafeHeaders(page), data: { job_id: hybrid },
  });
  expect(definition.status(), await definition.text()).toBe(201);
  const hybridRun = await page.request.post(`/api/v1/workflows/${(await definition.json()).id}/execute`, {
    headers: await unsafeHeaders(page),
  });
  expect(hybridRun.status()).toBe(202);
  const hybridId = (await hybridRun.json()).id;
  await waitForWorkflow(page, hybridId, "failed");
  expect(await (await page.request.get(`/api/v1/workflow-runs/${hybridId}/nodes`)).json()).toEqual(
    expect.arrayContaining([expect.objectContaining({ status: "failed", error_code: "ai_disabled" })]),
  );
});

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
