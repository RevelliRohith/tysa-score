import { Page, Locator, expect } from '@playwright/test';
import { BasePage } from './BasePage';

/**
 * Page Object for the TYSA Score Sign In page (/accounts/login/).
 */
export class LoginPage extends BasePage {
  readonly emailInput: Locator;
  readonly passwordInput: Locator;
  readonly togglePasswordButton: Locator;
  readonly signInButton: Locator;
  readonly registerAthleteLink: Locator;
  readonly registerJudgeLink: Locator;
  readonly errorAlert: Locator;
  readonly heading: Locator;

  constructor(page: Page) {
    super(page);
    this.emailInput = page.locator('input[name="email"]');
    this.passwordInput = page.locator('#passwordInput');
    this.togglePasswordButton = page.locator('button[onclick="togglePassword()"]');
    this.signInButton = page.locator('button[type="submit"]', { hasText: 'Sign in' });
    this.registerAthleteLink = page.locator('a', { hasText: 'Register as athlete' });
    this.registerJudgeLink = page.locator('a', { hasText: 'Register as judge' });
    this.errorAlert = page.locator('.bg-rose-50');
    this.heading = page.locator('h1');
  }

  async open(): Promise<void> {
    await this.goto('/accounts/login/');
  }

  async login(email: string, password: string): Promise<void> {
    await this.emailInput.fill(email);
    await this.passwordInput.fill(password);
    await this.signInButton.click();
  }

  async togglePasswordVisibility(): Promise<void> {
    await this.togglePasswordButton.click();
  }

  async expectLoaded(): Promise<void> {
    await expect(this.page).toHaveTitle(/Sign In - TYSA Score/i);
    await expect(this.emailInput).toBeVisible();
    await expect(this.passwordInput).toBeVisible();
    await expect(this.signInButton).toBeVisible();
  }
}
