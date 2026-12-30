// The rules of web/DESIGN.md a machine can hold.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve, sep } from "node:path";
import { describe, expect, it } from "vitest";

const SRC = resolve(import.meta.dirname, "..");
const filesUnder = (dir: string): string[] =>
  readdirSync(dir).flatMap((name) => (statSync(join(dir, name)).isDirectory() ? filesUnder(join(dir, name)) : [join(dir, name)]));
const sources = filesUnder(SRC)
  .filter((path) => /\.(tsx?|css)$/.test(path) && !/\.test\.tsx?$/.test(path) && !path.endsWith("schema.gen.ts"))
  .map((path) => ({ path: relative(SRC, path).split(sep).join("/"), text: readFileSync(path, "utf8") }));

/** A literal colour: #abc, #aabbcc, rgb(), hsl(). */
const RAW_COLOUR = /#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})\b|\b(?:rgba?|hsla?)\(/gi;
/** Tailwind's own palette (`text-red-500`), which would bypass the tokens as surely as a hex value. */
const PALETTE = /\b(?:bg|text|border|ring|from|to|via|fill|stroke|accent|outline)-(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose|white|black)(?:-\d{2,3})?\b/g;
/** The blocks of app/styles.css that define the tokens. */
const TOKEN_BLOCKS = /(?::root(?:\[[^\]]*\]|:not\([^)]*\))?|@theme inline)\s*\{[^{}]*\}/g;

/** The colours a block of tokens sets, by name. */
const tokens = (block: string) => Object.fromEntries([...block.matchAll(/--([\w-]+):\s*(#[0-9a-f]{6})/g)].map((match) => [match[1], match[2] ?? ""]));
/** WCAG 2.2, relative luminance and contrast ratio. */
const luminance = (hex: string) => {
  const [r = 0, g = 0, b = 0] = [1, 3, 5].map((at) => Number.parseInt(hex.slice(at, at + 2), 16) / 255).map((value) => (value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const contrast = (a: string, b: string) => (Math.max(luminance(a), luminance(b)) + 0.05) / (Math.min(luminance(a), luminance(b)) + 0.05);

const outsideTheTokens = (path: string, text: string) => (path === "app/styles.css" ? text.replace(TOKEN_BLOCKS, "") : text);

describe("web/DESIGN.md", () => {
  it("reads the sources it claims to check", () => {
    expect(sources.map((file) => file.path)).toEqual(expect.arrayContaining(["app/styles.css", "features/chat/ui/ApprovalCard.tsx"]));
  });

  it("takes every colour from the tokens in app/styles.css", () => {
    const raw = sources.flatMap(({ path, text }) =>
      [...(outsideTheTokens(path, text).match(RAW_COLOUR) ?? []), ...(text.match(PALETTE) ?? [])].map((found) => `${path}: ${found}`),
    );
    expect(raw).toEqual([]);
  });

  it("keeps every button of the folded navigation: signing out was one of the things folding hid", () => {
    expect(sources.filter(({ text }) => /<button[^>]*group-data-folded\/nav:hidden/.test(text)).map(({ path }) => path)).toEqual([]);
  });

  it("keeps every kind of text readable on every surface it is put on, in both themes (WCAG AA: 4.5 to 1)", () => {
    const css = sources.find((file) => file.path === "app/styles.css")?.text ?? "";
    const block = (start: string) => tokens(css.slice(css.indexOf(start), css.indexOf("}", css.indexOf(start))));
    const light = block(":root {");
    const themes = { light, dark: { ...light, ...block(':root[data-theme="dark"]') }, "the system's dark": { ...light, ...block(':root:not([data-theme="light"])') } };
    expect(contrast("#000000", "#ffffff")).toBeCloseTo(21);
    const unreadable = Object.entries(themes).flatMap(([theme, token]) =>
      [
        ...["text", "text-secondary", "text-muted"].flatMap((text) => ["bg", "bg-elevated", "sidebar-bg", "surface", "surface-hover"].map((on) => [text, on])),
        ...["accent", "danger", "warning", "success"].flatMap((text) => ["bg", "bg-elevated"].map((on) => [text, on])),
      ]
        .map(([text = "", on = ""]) => ({ what: `${theme}: ${text} on ${on}`, ratio: contrast(token[text] ?? "", token[on] ?? "") }))
        .filter(({ ratio }) => !(ratio >= 4.5))
        .map(({ what, ratio }) => `${what} is ${ratio.toFixed(2)}`),
    );
    expect(unreadable).toEqual([]);
  });

  it("sets no text smaller than 12 pixels", () => {
    const small = sources.flatMap(({ path, text }) =>
      [...text.matchAll(/text-\[(0?\.\d+)rem\]/g)].filter((match) => Number(match[1]) < 0.75).map((match) => `${path}: ${match[0]}`),
    );
    expect(small).toEqual([]);
  });

  it("the rule itself rejects what it should", () => {
    expect("color: #fff; background: rgb(0 0 0)".match(RAW_COLOUR)).toHaveLength(2);
    expect('className="text-red-500 bg-white"'.match(PALETTE)).toHaveLength(2);
    expect('className="text-danger bg-surface"'.match(PALETTE)).toBeNull();
    expect(outsideTheTokens("app/styles.css", ":root { --a: #fff; }\n.x { color: #000; }").match(RAW_COLOUR)).toEqual(["#000"]);
  });

  it("positions every box that scrolls: a screen-reader label is absolute, and in an unpositioned box it stretches the whole page", () => {
    const unpositioned = sources.flatMap(({ path, text }) =>
      (text.match(/"[^"\n]*(?<![\w:-])overflow(?:-y)?-auto\b[^"\n]*"/g) ?? [])
        .filter((classes) => !/(?<![\w:-])relative\b/.test(classes))
        .map((classes) => `${path}: ${classes}`),
    );
    expect(unpositioned).toEqual([]);
  });

  it("puts no tool's identifier on screen: the server's label or nothing", () => {
    // `call.name` and `step.tool` may be used to pair and to detect, and shown only inside the approval card's Technical details.
    const shown = sources
      .filter(({ path }) => path.endsWith(".tsx") && path !== "features/chat/ui/ApprovalCard.tsx")
      .flatMap(({ path, text }) => (text.match(/>\s*\{[^{}]*\b(?:step|item|call|tc)\.(?:tool|name)\b[^{}]*\}/g) ?? []).map((found) => `${path}: ${found}`));
    expect(shown).toEqual([]);
    expect(sources.find(({ path }) => path === "features/chat/ui/ApprovalCard.tsx")?.text.match(/\bcall\.name\b/g)).toHaveLength(1);
  });
});
