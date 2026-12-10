/**
 * Browser walkthrough of every page plus one full simulated call that ends in an order.
 *
 * Needs: the backend on :8000 started on a FRESH database with the clock fixed at 2026-11-20 12:30 (see README),
 * and `npm run dev` on :5173. Uses the installed Google Chrome (playwright-core downloads no browser).
 * Screenshots go to e2e/screenshots/. Exits non-zero on any console error or failed API call.
 */
import { mkdirSync } from "node:fs";
import { chromium } from "playwright-core";
const OUT = new URL("./screenshots", import.meta.url).pathname;
mkdirSync(OUT, { recursive: true });
const BASE = process.env.E2E_BASE ?? "http://127.0.0.1:5173";
const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH, headless: true }
  : { channel: "chrome", headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
const problems = [];
page.on("console", (m) => { if (m.type() === "error" || m.type() === "warning") problems.push(`[${m.type()}] ${page.url()} ${m.text()}`); });
page.on("pageerror", (e) => problems.push(`[pageerror] ${page.url()} ${e.message}`));
page.on("response", (r) => { if (r.url().includes("/api/") && r.status() >= 400) problems.push(`[http ${r.status()}] ${r.url()}`); });

async function visit(path, name, waitText) {
  await page.goto(BASE + path, { waitUntil: "networkidle" });
  if (waitText) await page.getByText(waitText, { exact: false }).first().waitFor({ timeout: 15000 });
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${OUT}/${name}.png`, fullPage: true });
  console.log("ok", path);
}

await visit("/overview", "01-overview", "Calls attempted");
await visit("/replenishment", "02-replenishment", "Retailer × SKU predictions");
await page.getByRole("button", { name: "Why?" }).first().click();
await page.waitForTimeout(300);
await page.screenshot({ path: `${OUT}/02b-replenishment-drawer.png` });
await page.keyboard.press("Escape");
await visit("/queue", "03-queue", "Start simulated call");
await page.getByRole("button", { name: "Why?" }).first().click();
await page.waitForTimeout(300);
await page.screenshot({ path: `${OUT}/03b-queue-why.png`, fullPage: true });

// start the call for R024 (Hindi, D003) via search
await page.getByLabel("Search").fill("R024");
await page.waitForTimeout(800);
await page.getByRole("button", { name: "Start simulated call" }).first().click();
await page.waitForURL(/\/calls\//, { timeout: 15000 });
await page.getByText("Conversation").first().waitFor();
await page.screenshot({ path: `${OUT}/04-call-opening.png`, fullPage: true });
const say = async (t) => {
  const before = await page.locator("div.whitespace-pre-wrap").count();
  await page.getByLabel("Retailer message").fill(t);
  await page.getByRole("button", { name: "Send" }).click();
  await page.waitForFunction((n) => document.querySelectorAll("div.whitespace-pre-wrap").length >= n + 2, before, { timeout: 15000 });
  await page.waitForTimeout(200);
};
for (const t of ["haan ji, main hi bol raha hoon", "haan", "Set Wet Hair Gel 10 piece chahiye", "bas itna hi"]) await say(t);
let state = await page.locator("[aria-label='State path'] span.bg-accent-600").innerText();
if (!/awaiting/i.test(state)) await say("nahi");
await page.screenshot({ path: `${OUT}/05-call-readback.png`, fullPage: true });
await say("haan, confirm kar do");
await page.getByText("Confirmed orders").first().waitFor({ timeout: 10000 });
await page.getByLabel("Tool calls").check();
await page.waitForTimeout(300);
await page.screenshot({ path: `${OUT}/06-call-confirmed.png`, fullPage: true });

await visit("/orders", "07-orders", "ORD-");
await page.getByRole("button", { name: "Details" }).first().click();
await page.waitForTimeout(300);
await page.screenshot({ path: `${OUT}/07b-order-details.png`, fullPage: true });
await visit("/retailers/R024", "08-retailer", "Replenishment predictions");
await visit("/retailers", "08b-retailers", "Retailer 360");
await visit("/exceptions", "09-exceptions", "Callbacks");
await page.getByRole("tab", { name: "Do-not-call" }).click();
await page.waitForTimeout(500);
await page.screenshot({ path: `${OUT}/09b-dnc.png`, fullPage: true });
await page.getByRole("tab", { name: "Suggestion feedback" }).click();
await page.waitForTimeout(500);
await page.screenshot({ path: `${OUT}/09c-feedback.png`, fullPage: true });
await visit("/analytics", "10-analytics", "Prediction evaluation");
await visit("/settings", "11-settings", "Voice capability by language");
await visit("/calls", "12-calls", "Recent calls");
await visit("/overview", "13-overview-after", "Calls attempted");
await browser.close();
console.log("PROBLEMS", problems.length);
for (const p of problems) console.log(p);
process.exit(problems.length ? 1 : 0);
