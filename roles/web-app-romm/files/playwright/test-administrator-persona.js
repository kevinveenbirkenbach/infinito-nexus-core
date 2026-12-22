const { test, expect } = require("@playwright/test");

const { assertCspInjections, assertUnauthenticatedLanding, gotoOnion, inAppLogout } = require("./personas");
const { isServiceEnabled } = require("./service-gating");
const { resolveTimeout } = require("./timeouts");

exports.register = function (shared) {
  const { env } = shared;

  // Exception: runAdminFlow presses Keycloak's own button with empty fields, because RomM hands over to Keycloak only a moment after the page loads.
  test("administrator: signs in, reaches the scan page and signs out", async ({ page }) => {
    await shared.signIn(page, shared.administrator);
    await assertCspInjections(page, { isEnabled: isServiceEnabled });

    await gotoOnion(page, `${env.baseUrl}/scan`);
    await expect(page.locator(".r-scan-card__start"), "only an administrator may scan").toBeVisible({
      timeout: resolveTimeout(30_000),
    });

    await gotoOnion(page, `${env.baseUrl}/`);
    await inAppLogout(page);
    await assertUnauthenticatedLanding(page, env.baseUrl);
  });
};
