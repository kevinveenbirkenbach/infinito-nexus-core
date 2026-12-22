const { test, expect } = require("@playwright/test");

const { gotoOnion } = require("./personas");
const { skipUnlessServiceEnabled } = require("./service-gating");
const { resolveTimeout } = require("./timeouts");

const ACCOUNT_CALLS = ["/users", "/users/invite-link", "/users/register", "/forgot-password", "/reset-password"];
const COVER = "/assets/romm/resources/roms/0/cover/small.webp";

exports.register = function (shared) {
  const { env } = shared;

  test("accounts: not even an administrator creates an account or a reset link past the platform", async ({ page }) => {
    skipUnlessServiceEnabled("sso");
    await gotoOnion(page, `${env.baseUrl}/login?bypass_autologin=true`);
    await shared.submitPasswordForm(page, shared.breakglass);
    await expect(page.locator(shared.ACCOUNT_MENU).first()).toBeVisible({ timeout: resolveTimeout(60_000) });

    const answers = await Promise.all(ACCOUNT_CALLS.map((path) => shared.api(page, "POST", path, {})));
    expect(answers.map((answer) => answer.status())).toEqual(ACCOUNT_CALLS.map(() => 403));
  });

  test("covers: a picture of the library needs a session", async ({ page }) => {
    expect((await page.request.get(`${env.baseUrl}${COVER}`)).status(), "a stranger must not reach the pictures").toBe(401);
    await shared.signIn(page, shared.administrator);
    expect((await page.request.get(`${env.baseUrl}${COVER}`)).status(), "a session must pass the check").toBe(404);
  });
};
