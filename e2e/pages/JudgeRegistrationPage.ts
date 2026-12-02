import { Page, Locator, expect } from '@playwright/test';
import { BasePage } from './BasePage';

/**
 * Page Object for the Universal Judge Registration page (/judges/apply/).
 */
export class JudgeRegistrationPage extends BasePage {
  readonly form: Locator;
  readonly submitButton: Locator;

  constructor(page: Page) {
    super(page);
    this.form = page.locator('form').first();
    this.submitButton = page.locator('button[type="submit"]').first();
  }

  async open(): Promise<void> {
    await this.goto('/judges/apply/');
  }

  async expectLoaded(): Promise<void> {
    await expect(this.page).toHaveURL(/\/judges\/apply\//);
    await expect(this.form).toBeVisible();
  }
}
