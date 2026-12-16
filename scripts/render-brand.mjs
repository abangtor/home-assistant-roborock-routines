// Build PNG branding from the original SVG sources using Chromium.
import { chromium } from "playwright";
import { access, readFile, readdir } from "node:fs/promises";
import { join } from "node:path";
const directory = new URL(
  "../custom_components/roborock_routines/brand/",
  import.meta.url,
);
let executablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE;
if (!executablePath) {
  const cache = join(process.env.HOME, ".cache/ms-playwright");
  const folders = (await readdir(cache))
    .filter((n) => /^chromium-\d+$/.test(n))
    .sort((a, b) => Number(b.split("-")[1]) - Number(a.split("-")[1]));
  for (const folder of folders) {
    for (const suffix of ["chrome-linux64/chrome", "chrome-linux/chrome"]) {
      try {
        await access(join(cache, folder, suffix));
        executablePath = join(cache, folder, suffix);
        break;
      } catch {}
    }
    if (executablePath) break;
  }
}
const browser = await chromium.launch({
  headless: true,
  executablePath,
  args: ["--no-sandbox"],
});
try {
  const page = await browser.newPage({ deviceScaleFactor: 1 });
  for (const theme of ["", "dark_"])
    for (const type of ["icon", "logo"])
      for (const scale of [1, 2]) {
        const width = (type === "icon" ? 256 : 512) * scale,
          height = (type === "icon" ? 256 : 128) * scale;
        let svg = await readFile(
          new URL(`${theme}${type}.svg`, directory),
          "utf8",
        );
        svg = svg.replace(
          /width="\d+" height="\d+"/,
          `width="${width}" height="${height}"`,
        );
        await page.setViewportSize({ width, height });
        await page.setContent(
          `<style>html,body{margin:0;background:transparent}svg{display:block}</style>${svg}`,
        );
        await page.screenshot({
          path: new URL(
            `${theme}${type}${scale === 2 ? "@2x" : ""}.png`,
            directory,
          ).pathname,
          omitBackground: true,
        });
      }
  console.log("Rendered light/dark icons and logos at 1x and 2x.");
} finally {
  await browser.close();
}
