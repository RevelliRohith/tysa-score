import { test as base } from '@playwright/test';
import { LoginPage } from '../pages/LoginPage';
import { AthleteRegistrationPage } from '../pages/AthleteRegistrationPage';
import { JudgeRegistrationPage } from '../pages/JudgeRegistrationPage';

export type AppFixtures = {
  loginPage: LoginPage;
  athleteRegPage: AthleteRegistrationPage;
  judgeRegPage: JudgeRegistrationPage;
};

export const test = base.extend<AppFixtures>({
  loginPage: async ({ page }, use) => {
    await use(new LoginPage(page));
  },
  athleteRegPage: async ({ page }, use) => {
    await use(new AthleteRegistrationPage(page));
  },
  judgeRegPage: async ({ page }, use) => {
    await use(new JudgeRegistrationPage(page));
  },
});

export { expect } from '@playwright/test';
