const { test, expect } = require("@playwright/test");

const { resolveTimeout } = require("./timeouts");

exports.register = function (shared) {
  const { env } = shared;

  test("library: without the operator's leave RomM cannot change the game folder", async ({ page }) => {
    test.skip(env.uploads, "this variant allows uploads");
    test.setTimeout(resolveTimeout(120_000));
    await shared.signIn(page, shared.administrator);

    const created = await shared.api(page, "POST", "/platforms", { fs_slug: `read-only-probe-${Date.now()}` });
    expect(created.status(), "the file system, not a missing right, must stop a new platform folder").toBe(500);
  });
};
