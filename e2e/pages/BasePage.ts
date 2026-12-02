import { Page, Locator, expect } from '@playwright/test';

/**
 * Base Page Object providing shared navigation and assertion helpers.
 */
export class BasePage {
  readonly page: Page;

  constructor(page: Page) {
    this.page = page;
  }

  /** Navigate to a relative path on the application. */
  async goto(path: string): Promise<void> {
    await this.page.goto(path, { waitUntil: 'domcontentloaded' });
  }

  /** Return the current page title. */
  async getTitle(): Promise<string> {
    return this.page.title();
  }

  /** Assert that the current URL matches the expected pattern. */
  async expectUrl(pattern: RegExp | string): Promise<void> {
    await expect(this.page).toHaveURL(pattern);
  }

  /** Wait for an element to be visible and return it. */
  async waitForVisible(locator: Locator): Promise<Locator> {
    await locator.waitFor({ state: 'visible' });
    return locator;
  }
}
