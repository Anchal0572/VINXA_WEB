# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: e2e.spec.ts >> VINXA happy path: dispatch bot -> transcript -> summary -> chat citations -> emails
- Location: tests\e2e.spec.ts:3:1

# Error details

```
Error: expect(locator).toBeVisible() failed

Locator: getByRole('heading', { name: 'Playwright E2E Sync' })
Expected: visible
Timeout: 5000ms
Error: element(s) not found

Call log:
  - Expect "toBeVisible" getByRole('heading', { name: 'Playwright E2E Sync' }) with timeout 5000ms
  - waiting for getByRole('heading', { name: 'Playwright E2E Sync' })

```

```yaml
- complementary:
  - link "VINXA":
    - /url: /dashboard
  - text: BETA
  - navigation "Main Navigation":
    - link "Dashboard":
      - /url: /dashboard
      - img
      - text: Dashboard
    - link "Meetings":
      - /url: /meetings
      - img
      - text: Meetings
    - link "Ask Vinxa":
      - /url: /chat
      - img
      - text: Ask Vinxa
    - link "Action Items":
      - /url: /action-items
      - img
      - text: Action Items
    - link "Benchmark":
      - /url: /benchmark
      - img
      - text: Benchmark
    - link "Admin Jobs":
      - /url: /admin
      - img
      - text: Admin Jobs
    - link "Settings":
      - /url: /settings
      - img
      - text: Settings
  - link "Account / Login":
    - /url: /login
  - button "Toggle color theme":
    - img
- main:
  - heading "Q4 Pricing & Diarization Architecture" [level=1]
  - text: Google Meet Completed 11/30/2026, 3:30:00 PM
  - tablist:
    - tab "Transcript" [selected]
    - tab "Summary"
    - tab "Action Items"
    - tab "Analytics"
    - tab "Emails"
    - tab "Chat"
  - img
  - textbox "Search in transcript":
    - /placeholder: Search transcript or speaker...
  - button "Anchal Keshri participant_stream 00:02 Welcome everyone. Let us finalize the Q4 pricing and hybrid retrieval targets.":
    - text: Anchal Keshri participant_stream 00:02
    - paragraph: Welcome everyone. Let us finalize the Q4 pricing and hybrid retrieval targets.
  - text: interruption Overlapping speech · 00:08
  - button "Priya Nair 00:08 We decided on $29 per seat for the starter tier with a 20% annual discount.":
    - text: Priya Nair 00:08
    - paragraph: We decided on $29 per seat for the starter tier with a 20% annual discount.
  - button "Rohan Verma 00:09 And pgvector HNSW keeps our retrieval latency under 200ms.":
    - text: Rohan Verma
    - img
    - text: 00:09
    - paragraph: And pgvector HNSW keeps our retrieval latency under 200ms.
  - button "Anchal Keshri participant_stream 00:13 Awesome, let's ship the demo by Friday.":
    - text: Anchal Keshri participant_stream 00:13
    - paragraph: Awesome, let's ship the demo by Friday.
- alert
```

# Test source

```ts
  1  | import { expect, test } from "@playwright/test";
  2  | 
  3  | test("VINXA happy path: dispatch bot -> transcript -> summary -> chat citations -> emails", async ({
  4  |   page,
  5  | }) => {
  6  |   await page.goto("/dashboard");
  7  |   await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
  8  | 
  9  |   // Paste Meet link and verify auto-detected platform pill
  10 |   const urlInput = page.getByLabel("Meeting link");
  11 |   await urlInput.fill("https://meet.google.com/abc-defg-hij");
  12 |   await expect(page.getByText("Google Meet").first()).toBeVisible();
  13 | 
  14 |   await page.getByLabel("Optional meeting title").fill("Playwright E2E Sync");
  15 |   await page.getByRole("button", { name: "Send Bot" }).click();
  16 | 
  17 |   // Redirects to /meetings/[id]
  18 |   await page.waitForURL(/\/meetings\/[0-9a-f-]+/);
  19 |   await expect(
  20 |     page.getByRole("heading", { name: "Playwright E2E Sync" })
> 21 |   ).toBeVisible();
     |     ^ Error: expect(locator).toBeVisible() failed
  22 | 
  23 |   // Wait for mock replay to complete and transcript segments to render
  24 |   await expect(page.getByText("Anchal Keshri").first()).toBeVisible({
  25 |     timeout: 15000,
  26 |   });
  27 | 
  28 |   // Summary tab
  29 |   await page.getByRole("tab", { name: "Summary" }).click();
  30 |   await expect(page.getByText("TL;DR")).toBeVisible({ timeout: 10000 });
  31 | 
  32 |   // Analytics tab
  33 |   await page.getByRole("tab", { name: "Analytics" }).click();
  34 |   await expect(page.getByText("Talk-Time Share")).toBeVisible();
  35 | 
  36 |   // Emails tab
  37 |   await page.getByRole("tab", { name: "Emails" }).click();
  38 |   await expect(
  39 |     page.getByRole("button", { name: "Generate Drafts" })
  40 |   ).toBeVisible();
  41 | 
  42 |   // Global Chat with citation
  43 |   await page.goto("/chat");
  44 |   await page
  45 |     .getByLabel("Ask Vinxa")
  46 |     .fill("Who is shipping the pgvector hybrid retriever?");
  47 |   await page.locator('button[type="submit"]').first().click();
  48 |   await expect(page.getByText(/Rohan Verma/).first()).toBeVisible({
  49 |     timeout: 15000,
  50 |   });
  51 | });
  52 | 
```