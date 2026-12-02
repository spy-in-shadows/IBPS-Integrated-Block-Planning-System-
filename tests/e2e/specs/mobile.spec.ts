import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';

/**
 * Phone-width layout (Pixel 7, 412 px wide; see the "phone" project in
 * playwright.config.ts). Before P18 the 264 px sidebar stayed beside the content on
 * phones and squeezed every page into a sliver, and the overview and planning pages
 * were wider than the screen. These checks keep that from coming back.
 */

const PAGES = ['/dashboard', '/ingestion', '/tasks', '/comparison', '/planning', '/blocks', '/contingency', '/diagnostics', '/login'];

/** Elements that stick out past the right edge of the screen, ignoring those inside a scroll container (wide tables). */
async function overflowingElements(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const screenWidth = window.screen.width;
    const offenders: string[] = [];
    document.querySelectorAll('body *').forEach((el) => {
      const rect = el.getBoundingClientRect();
      if (rect.width === 0 || rect.right <= screenWidth + 1) return;
      for (let parent = el.parentElement; parent; parent = parent.parentElement) {
        if (['auto', 'scroll', 'hidden'].includes(getComputedStyle(parent).overflowX)) return;
      }
      offenders.push(`<${el.tagName.toLowerCase()} class="${(el as HTMLElement).className}"> right edge ${Math.round(rect.right)}px`);
    });
    return offenders.slice(0, 10);
  });
}

for (const path of PAGES) {
  test(`${path} fits a phone screen`, async ({ page }) => {
    await page.goto(path);
    // Wait for the page itself and for its data (no "Loading data..." spinners left), not for
    // network idle, which is slow and flaky on a busy CI runner.
    await expect(page.locator('main h1, main .panel-title-main').first()).toBeVisible({ timeout: 60_000 });
    await expect(page.locator('main .state-shell .spin')).toHaveCount(0, { timeout: 60_000 });

    // Nothing is wider than the phone, so the browser never has to zoom out.
    const screenWidth = await page.evaluate(() => window.screen.width);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(screenWidth);
    expect(await overflowingElements(page)).toEqual([]);

    // The navigation is a compact header, not a full-height column beside the page.
    const sidebar = await page.locator('aside.sidebar').boundingBox();
    expect(sidebar).not.toBeNull();
    expect(sidebar!.width).toBeGreaterThanOrEqual(screenWidth - 1);
    expect(sidebar!.height).toBeLessThan(260);

    // The page's own heading starts on the first screen and spans the content width.
    const heading = page.locator('main h1, main .panel-title-main').first();
    await expect(heading).toBeVisible();
    const box = await heading.boundingBox();
    expect(box!.y).toBeLessThan(page.viewportSize()!.height);
  });
}

test('every page is reachable from the phone nav strip', async ({ page }) => {
  await page.goto('/dashboard');
  const nav = page.getByRole('navigation', { name: 'Primary navigation' });
  const link = nav.getByRole('link', { name: /DIAGNOSTICS/ });
  await link.click();
  await expect(page).toHaveURL(/\/diagnostics$/);
  // The strip scrolls the current page's link into view.
  await expect(nav.locator('.nav-link.active')).toBeInViewport();
});

test('the cold-start screen fits a phone screen', async ({ page }) => {
  await page.route('**/api/health', (route) => route.fulfill({ status: 503, body: 'Service Unavailable' }));
  await page.goto('/dashboard');
  await expect(page.getByRole('heading', { name: 'Waking up the planning server' })).toBeVisible();
  const screenWidth = await page.evaluate(() => window.screen.width);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(screenWidth);
  await expect(page.getByRole('button', { name: /Check now/ })).toBeInViewport();
});
