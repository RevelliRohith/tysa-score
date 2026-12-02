import { test, expect } from '../fixtures/testFixtures';

test.describe('Public Registration Flows @registration', () => {
  test('TC-REG-01: Athlete registration Step 1 form loads', async ({ athleteRegPage }) => {
    await athleteRegPage.openStep1();
    await athleteRegPage.expectStep1Loaded();
    await expect(athleteRegPage.submitButton).toBeVisible();
  });

  test('TC-REG-02: Universal Judge registration form loads', async ({ judgeRegPage }) => {
    await judgeRegPage.open();
    await judgeRegPage.expectLoaded();
    await expect(judgeRegPage.submitButton).toBeVisible();
  });
});
