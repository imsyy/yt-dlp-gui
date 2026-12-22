import MarkdownIt from "markdown-it";

export const getReleaseNotesLink = (value: string): string | null => {
  try {
    const url = new URL(value);
    return (url.protocol === "https:" || url.protocol === "http:") && !url.username && !url.password
      ? url.href
      : null;
  } catch {
    return null;
  }
};

const markdown = new MarkdownIt({ html: false, linkify: true });
markdown.validateLink = (value) => getReleaseNotesLink(value) !== null;

// Do not load remote images or navigate the updater webview.
markdown.renderer.rules.image = (tokens, index) => markdown.utils.escapeHtml(tokens[index].content);
markdown.renderer.rules.link_open = (tokens, index, options, _env, renderer) => {
  const token = tokens[index];
  const href = token.attrGet("href");
  const url = typeof href === "string" ? getReleaseNotesLink(href) : null;
  token.attrSet("href", "#");
  if (url) token.attrSet("data-release-url", url);
  return renderer.renderToken(tokens, index, options);
};

export const renderReleaseNotes = (notes: string): string => markdown.render(notes);
