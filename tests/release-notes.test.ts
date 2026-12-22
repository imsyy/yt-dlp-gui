import { expect, test } from "vitest";
import { renderReleaseNotes } from "@/utils/release-notes";

test("renders GitHub release headings, lists and links", () => {
  const html = renderReleaseNotes(
    "## What's Changed\n\n- **Fix** downloads\n- [Compare](https://github.com/imsyy/yt-dlp-gui/compare/v1...v2)\n\nhttps://github.com/imsyy/yt-dlp-gui/releases/latest",
  );
  expect(html).toContain("<h2>What's Changed</h2>");
  expect(html).toContain("<li><strong>Fix</strong> downloads</li>");
  expect(html).toContain(
    'href="#" data-release-url="https://github.com/imsyy/yt-dlp-gui/compare/v1...v2"',
  );
  expect(html).toContain('data-release-url="https://github.com/imsyy/yt-dlp-gui/releases/latest"');
});

test("does not activate raw HTML, images or non-web links", () => {
  const html = renderReleaseNotes(
    "<script>alert(1)</script>\n\n![preview](https://example.com/image.png)\n\n[unsafe](javascript:alert(1)) [relative](/private)",
  );
  expect(html).toContain("&lt;script&gt;");
  expect(html).toContain("<p>preview</p>");
  expect(html).not.toMatch(/<(?:script|img|a)\b/);
});
