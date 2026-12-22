const { test, expect } = require("@playwright/test");

const { gotoOnion, runAdminFlow } = require("./personas");
const { resolveTimeout } = require("./timeouts");

exports.register = function () {
  test("administrator: signs in, reaches the scan page and signs out", async ({ page }) => {
    await runAdminFlow(page, {
      adminInteraction: async (adminPage) => {
        const home = adminPage.url();
        await gotoOnion(adminPage, new URL("/scan", home).href);
        await expect(adminPage.locator(".r-scan-card__start"), "only an administrator may scan").toBeVisible({
          timeout: resolveTimeout(30_000),
        });
        await gotoOnion(adminPage, home);
      },
    });
  });
};
