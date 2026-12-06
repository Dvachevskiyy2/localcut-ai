import { test, expect } from "@playwright/test";

test("review, edit subtitles, select, export, and download", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.goto("/");
  await page.getByRole("button", { name: /Демонстрация студии/ }).click();
  await expect(page.getByRole("heading", { name: "Демонстрация студии" })).toBeVisible();
  await expect(page.locator(".segment-card")).toHaveCount(3);
  await expect.poll(() => page.locator(".source-panel video").evaluate((video: HTMLVideoElement) => video.readyState)).toBeGreaterThan(0);
  await page.screenshot({ path: "test-results/studio-desktop.png", fullPage: true });

  await page.getByRole("button", { name: "Текст и субтитры", exact: true }).click();
  const firstLine = page.getByRole("textbox", { name: "Фраза 1", exact: true });
  await expect(firstLine).toHaveValue("Почему короткие видео удерживают внимание?");
  await firstLine.fill("Почему короткие истории удерживают внимание?");
  await expect(page.getByRole("button", { name: /Экспортировать/ })).toBeDisabled();
  await page.getByRole("button", { name: /Сохранить · 1/ }).click();
  await expect(page.getByRole("button", { name: "Сохранить", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: /^Моменты/ }).click();

  await page.getByRole("button", { name: "Снять выбор", exact: true }).click();
  await expect(page.locator(".segment-check input:checked")).toHaveCount(0);
  await page.locator(".segment-check input").first().check();
  await expect(page.getByRole("button", { name: "Экспортировать · 1", exact: true })).toBeEnabled();
  await page.getByRole("button", { name: "Экспортировать · 1", exact: true }).click();
  await expect(page.locator(".studio-job.done")).toBeVisible({ timeout: 45_000 });
  await page.getByRole("button", { name: /^Готовые ролики/ }).click();
  await expect(page.locator(".output-card")).toHaveCount(1);
  await expect.poll(() => page.locator(".output-card video").evaluate((video: HTMLVideoElement) => video.readyState)).toBeGreaterThan(0);
  await expect(page.getByRole("link", { name: "SRT", exact: true })).toBeVisible();
  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("link", { name: "Скачать ZIP · 1" }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe("localcut-studio-demo.zip");
  expect(await download.failure()).toBeNull();
  expect(errors).toEqual([]);
});

test("mobile workspace fits the viewport and adds a manual clip", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await page.getByRole("button", { name: /Демонстрация студии/ }).click();
  await expect(page.getByRole("heading", { name: "Демонстрация студии" })).toBeVisible();
  await page.getByRole("button", { name: "+ Фрагмент от курсора", exact: true }).click();
  await expect(page.locator(".segment-card")).toHaveCount(4);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  await page.screenshot({ path: "test-results/studio-mobile.png", fullPage: true });
});
