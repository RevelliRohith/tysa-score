import { test, expect } from '../fixtures/testFixtures';

test.describe('Authentication & Sign In @auth', () => {
  test('TC-AUTH-01: Login page renders all required elements', async ({ loginPage }) => {
    await loginPage.open();
    await loginPage.expectLoaded();
    await expect(loginPage.heading).toContainText('Welcome to');
    await expect(loginPage.registerAthleteLink).toBeVisible();
    await expect(loginPage.registerJudgeLink).toBeVisible();
  });

  test('TC-AUTH-02: Password visibility toggle switches input type', async ({ loginPage }) => {
    await loginPage.open();
    await loginPage.passwordInput.fill('SecretPass123!');
    await expect(loginPage.passwordInput).toHaveAttribute('type', 'password');

    await loginPage.togglePasswordVisibility();
    await expect(loginPage.passwordInput).toHaveAttribute('type', 'text');

    await loginPage.togglePasswordVisibility();
    await expect(loginPage.passwordInput).toHaveAttribute('type', 'password');
  });

  test('TC-AUTH-03: Invalid credentials display error and stay on login page', async ({ loginPage }) => {
    await loginPage.open();
    await loginPage.login('invalid.user@tysa.org', 'WrongPassword999');

    await loginPage.expectUrl(/\/accounts\/login\//);
    await expect(loginPage.errorAlert).toBeVisible();
  });

  test('TC-AUTH-04: Register as athlete link navigates to Step 1', async ({ loginPage, page }) => {
    await loginPage.open();
    await loginPage.registerAthleteLink.click();
    await expect(page).toHaveURL(/\/register\/athlete\/step-1\//);
  });

  test('TC-AUTH-05: Register as judge link navigates to Judge Apply', async ({ loginPage, page }) => {
    await loginPage.open();
    await loginPage.registerJudgeLink.click();
    await expect(page).toHaveURL(/\/judges\/apply\//);
  });
});
