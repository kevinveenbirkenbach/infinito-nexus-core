const { test, expect } = require("@playwright/test");

const { assertDesignTokens, assertReadable, assertToken } = require("./design");
const { decodeDotenvQuotedValue, gotoOnion } = require("./personas");
const { skipUnlessServiceEnabled } = require("./service-gating");
const { resolveTimeout } = require("./timeouts");

const title = decodeDotenvQuotedValue(process.env.DESIGN_TITLE);
const pictures = [process.env.DESIGN_BRAND_URL, process.env.DESIGN_FAVICON_URL, process.env.DESIGN_LOGO_URL].map(
  (value) => decodeDotenvQuotedValue(value),
);

exports.register = function (shared) {
  const { env } = shared;

  test("design: the library follows the platform's colors", async ({ page }) => {
    skipUnlessServiceEnabled("design");
    await shared.signIn(page, shared.administrator);
    await assertDesignTokens(page, "romm");
    await assertToken(page, "body", "background-color", "--design-surface-1", "library");
    await assertReadable(page, [shared.ACCOUNT_MENU], "library");
  });

  test("design: title and pictures of the platform reach the page", async ({ page }) => {
    skipUnlessServiceEnabled("design");
    await gotoOnion(page, `${env.baseUrl}/login?bypass_autologin=true`);
    await expect(page.locator(shared.PASSWORD)).toBeVisible({ timeout: resolveTimeout(30_000) });
    if (title) await expect(page).toHaveTitle(new RegExp(title.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")));
    for (const picture of pictures.filter(Boolean)) {
      expect((await page.request.get(picture)).status(), `${picture} must be served`).toBe(200);
    }
  });
};
