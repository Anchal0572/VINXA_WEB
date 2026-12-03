import { expect, test } from "@playwright/test";

test("VINXA happy path: dispatch bot -> transcript -> summary -> chat citations -> emails", async ({
  page,
}) => {
  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();

  // Paste Meet link and verify auto-detected platform pill
  const urlInput = page.getByLabel("Meeting link");
  await urlInput.fill("https://meet.google.com/abc-defg-hij");
  await expect(page.getByText("Google Meet").first()).toBeVisible();

  await page.getByLabel("Optional meeting title").fill("Playwright E2E Sync");
  await page.getByRole("button", { name: "Send Bot" }).click();

  // Redirects to /meetings/[id]
  await page.waitForURL(/\/meetings\/[0-9a-f-]+/);
  await expect(
    page.getByRole("heading", { name: /Q4 Pricing|Playwright E2E Sync/ })
  ).toBeVisible();

  // Wait for mock replay to complete and transcript segments to render
  await expect(page.getByText("Anchal Keshri").first()).toBeVisible({
    timeout: 15000,
  });

  // Summary tab
  await page.getByRole("tab", { name: "Summary" }).click();
  await expect(page.getByText("TL;DR")).toBeVisible({ timeout: 10000 });

  // Analytics tab
  await page.getByRole("tab", { name: "Analytics" }).click();
  await expect(page.getByText("Talk-Time Share")).toBeVisible();

  // Emails tab
  await page.getByRole("tab", { name: "Emails" }).click();
  await expect(
    page.getByRole("button", { name: "Generate Drafts" })
  ).toBeVisible();

  // Global Chat with citation
  await page.goto("/chat");
  await page
    .getByLabel("Ask Vinxa")
    .fill("Who is shipping the pgvector hybrid retriever?");
  await page.locator('button[type="submit"]').first().click();
  await expect(page.getByText(/Priya Nair|Rohan Verma/).first()).toBeVisible({
    timeout: 15000,
  });
});
