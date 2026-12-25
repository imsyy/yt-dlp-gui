import { afterAll, beforeAll, expect, it, vi } from "vitest";

let i18n: typeof import("@/locales").default;
let formatError: typeof import("@/utils/format").formatError;
let localeEntries: typeof import("@/locales").localeEntries;

beforeAll(async () => {
  await import("vue");
  await import("naive-ui");
  vi.stubGlobal("document", { documentElement: {} });
  vi.stubGlobal("navigator", { language: "en-US" });
  ({ default: i18n, localeEntries } = await import("@/locales"));
  ({ formatError } = await import("@/utils/format"));
});

afterAll(() => {
  vi.unstubAllGlobals();
});

it("translates Netscape cookie validation errors and preserves the failing line number", () => {
  for (const { code } of localeEntries) {
    i18n.global.locale.value = code;
    for (const key of [
      "err_invalid_cookie_line",
      "err_invalid_cookie_header",
      "err_empty_cookie_file",
    ]) {
      const i18nKey = `errors.${key}`;
      expect(i18n.global.te(i18nKey, code), `${code}: ${key}`).toBe(true);
      const raw = key === "err_invalid_cookie_line" ? `${key}:7` : key;
      const expected = i18n.global.t(i18nKey) + (key === "err_invalid_cookie_line" ? ": 7" : "");
      expect(formatError(raw)).toBe(expected);
    }
  }
  i18n.global.locale.value = "ru-RU";
  expect(formatError("err_invalid_cookie_line:1")).toBe(
    "Неверная строка в файле cookies формата Netscape, номер строки: 1",
  );
});
