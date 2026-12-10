/**
 * Browser check of the live agent dashboard (home page) with the rule-based engine: one full order call typed as
 * the retailer, End & Reset, then a blocked do-not-call retailer. Voice output is switched off so no speech API is
 * called. Needs the backend (LLM_PROVIDER=rule_based, fresh database, clock 2026-11-20 12:30) and the dev server.
 * Exits non-zero on any console error or unexpected failed API call.
 */
import { mkdirSync } from "node:fs";
import { chromium } from "playwright-core";

const OUT = process.env.E2E_SHOTS ?? new URL("./screenshots", import.meta.url).pathname;
mkdirSync(OUT, { recursive: true });
const BASE = process.env.E2E_BASE ?? "http://127.0.0.1:5173";
const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH, headless: true }
  : { channel: "chrome", headless: true });
const page = await browser.newPage({ viewport: { width: 1600, height: 900 } });
const problems = [];
const expected409 = [];
page.on("console", (m) => {
  // the browser logs the expected 409 (do-not-call refusal) as a failed resource
  if (m.type() === "error" && !/status of 409/.test(m.text())) problems.push(`[console] ${m.text()}`);
});
page.on("pageerror", (e) => problems.push(`[pageerror] ${e.message}`));
page.on("response", (r) => {
  if (!r.url().includes("/api/") || r.status() < 400) return;
  if (r.status() === 409 && r.url().endsWith("/api/calls")) expected409.push(r.url()); else problems.push(`[http ${r.status()}] ${r.url()}`);
});
const shot = (name) => page.screenshot({ path: `${OUT}/${name}.png` });
const agentTurns = () => page.getByText(/^Agent · turn/).count();

await page.goto(BASE + "/", { waitUntil: "networkidle" });
await page.evaluate(() => localStorage.clear());
await page.goto(BASE + "/", { waitUntil: "networkidle" });
await page.getByRole("button", { name: "Start Call" }).waitFor();
await page.getByLabel("Retailer", { exact: true }).selectOption("R024");
await page.getByText(/^✓\s?ELIGIBLE$/).waitFor();
await shot("a1-ready");

await page.getByRole("button", { name: /Voice Output: On/ }).click();
await page.getByRole("button", { name: "Start Call" }).click();
await page.getByText("Agent · turn 0").waitFor({ timeout: 20000 });

const lines = ["haan ji, main hi bol raha hoon", "haan", "Set Wet Hair Gel 10 piece chahiye", "bas itna hi", "nahi",
  "nahi, 15 kar do", "haan, confirm kar do"];
for (const line of lines) {
  const before = await agentTurns();
  await page.getByLabel("Retailer message").fill(line);
  await page.getByRole("button", { name: "Send" }).click();
  await page.waitForFunction((n) => document.querySelectorAll("div").length && [...document.querySelectorAll("div")]
    .filter((d) => /^Agent · turn/.test(d.textContent ?? "") && d.children.length === 0).length > n, before, { timeout: 20000 });
  console.log("sent:", line);
}
await page.getByText("Ended · Order placed").waitFor({ timeout: 10000 });
await page.getByText(/^✓\s?PLACED$/).waitFor();
await shot("a2-order-placed");
await page.getByRole("button", { name: "Audit log" }).click();
await page.getByText("Audit log for this call").waitFor();
await page.getByText("CALL_STARTED").first().waitFor();
await shot("a3-audit");
await page.getByRole("button", { name: "Close", exact: true }).last().click();

// a second call the same day is refused; End & Reset clears it
await page.getByRole("button", { name: "End & Reset" }).click();
await page.getByText(/R024 reset/).waitFor({ timeout: 30000 });
await shot("a4-reset");
await page.getByRole("button", { name: "Start Call" }).click();
await page.getByText("Agent · turn 0").waitFor({ timeout: 20000 });
await page.getByRole("button", { name: "End & Reset" }).click();
await page.getByText(/R024 reset/).waitFor({ timeout: 30000 });

// do-not-call preset: the server refuses the call
await page.getByRole("button", { name: /Do-Not-Call/ }).click();
await page.getByText(/NOT ELIGIBLE/).waitFor();
await page.getByRole("button", { name: "Start Call" }).click();
await page.getByText(/cannot be called now/).waitFor({ timeout: 10000 });
await shot("a5-dnc");

// clock: Window start for a Tamil retailer whose window is not open at 12:30
await page.getByRole("button", { name: /Tamil/ }).click();
await page.waitForTimeout(3000);
await shot("a6-tamil");

await browser.close();
if (expected409.length !== 1) problems.push(`expected exactly one refused call (DNC), saw ${expected409.length}`);
if (problems.length) { console.error(problems.join("\n")); process.exit(1); }
console.log("agent dashboard check passed");
