import { test, expect } from '../fixtures/testFixtures';

test.describe('Navigation & Access Control @navigation', () => {
  test('TC-NAV-01: Unauthenticated root path redirects to login', async ({ page }) => {
    await page.goto('/');
    await expect(page).toHaveURL(/\/accounts\/login\//);
  });

  const protectedRoutes = ['/dashboard/', '/championships/', '/competition/stage/'];

  for (const route of protectedRoutes) {
    test(`TC-NAV-02: Protected route ${route} redirects unauthenticated user to login`, async ({ page }) => {
      await page.goto(route);
      await expect(page).toHaveURL(/\/accounts\/login\//);
    });
  }
});
