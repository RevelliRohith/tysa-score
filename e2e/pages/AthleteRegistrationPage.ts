import { Page, Locator, expect } from '@playwright/test';
import { BasePage } from './BasePage';

/**
 * Page Object for the 5-step Athlete Registration flow (/register/athlete/step-1/).
 */
export class AthleteRegistrationPage extends BasePage {
  readonly form: Locator;
  readonly submitButton: Locator;

  constructor(page: Page) {
    super(page);
    this.form = page.locator('form').first();
    this.submitButton = page.locator('button[type="submit"]').first();
  }

  async openStep1(): Promise<void> {
    await this.goto('/register/athlete/step-1/');
  }

  async expectStep1Loaded(): Promise<void> {
    await expect(this.page).toHaveURL(/\/register\/athlete\/step-1\//);
    await expect(this.form).toBeVisible();
  }
}
