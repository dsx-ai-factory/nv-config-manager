/*
 * SPDX-FileCopyrightText: Copyright (c) 2024-2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
import { chmod, mkdir, mkdtemp, readFile, readdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";

import { generateFoundationsStyles } from "../../scripts/fetch-kui-styles.mjs";

const VERSION = "1.31.2";
const CDN = `https://webassets.nvidia.com/kaizen-ui-foundations/${VERSION}`;
const FONT = "https://assets.example.test/fonts/regular.woff2";
const FONT_BYTES = new Uint8Array(Buffer.from("wOF2test-font"));
const LICENSE_SOURCE = "ui/scripts/JetBrainsMono-OFL.txt";
const LICENSE_TEXT = "Copyright 2020 The JetBrains Mono Project Authors\nSIL OPEN FONT LICENSE Version 1.1\nFixture license text.";
const temporaryDirectories: string[] = [];

afterEach(async () => {
  await Promise.all(temporaryDirectories.splice(0).map((directory) =>
    rm(directory, { recursive: true, force: true })
  ));
});

async function fixture() {
  const directory = await mkdtemp(path.join(tmpdir(), "foundations-styles-"));
  temporaryDirectories.push(directory);
  const packageDirectory = path.join(directory, "installed-package");
  const outputDirectory = path.join(directory, "generated");
  await mkdir(packageDirectory);
  const packageJsonPath = path.join(packageDirectory, "package.json");
  await writeFile(packageJsonPath, JSON.stringify({
    name: "@nvidia/foundations-react-core", version: VERSION,
  }));
  for (const filename of ["LICENSE.md", "LICENSES.txt", "NOTICE.md"]) {
    await writeFile(path.join(packageDirectory, filename), `Package notice: ${filename}`);
  }
  const fontLicensePath = path.join(directory, "JetBrainsMono-OFL.txt");
  await writeFile(fontLicensePath, LICENSE_TEXT);
  // Most scenarios record fresh hashes; the lock tests below turn verification on.
  return { packageJsonPath, outputDirectory, fontLicensePath, lockPath: path.join(directory, "kui-assets.lock.json"), updateLock: true };
}

function mockFetch(base: string, components = ".nv-button{color:green}") {
  return vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url === `${CDN}/base-external.css`) return new Response(base, { headers: { "content-type": "text/css" } });
    if (url === `${CDN}/components.css`) return new Response(components, { headers: { "content-type": "text/css" } });
    if (url === FONT) return new Response(FONT_BYTES, { headers: { "content-type": "font/woff2" } });
    throw new Error(`Unexpected download: ${url}`);
  });
}

describe("Foundations stylesheet generation", () => {
  it("uses the installed exact version, preserves stylesheet order/data/notices, and bundles deduplicated fonts", async () => {
    const options = await fixture();
    const embedded = 'url("data:image/svg+xml,%3Csvg%3E(test)%3C/svg%3E")';
    const base = `/* Keep vendor attribution */ @font-face{src:url('${FONT}')} .icon{mask:${embedded}}`;
    const fetchImpl = mockFetch(base, `.nv-button{src:url(${FONT})}`);

    const result = await generateFoundationsStyles({ ...options, fetchImpl });

    expect(result.version).toBe(VERSION);
    expect(fetchImpl.mock.calls.map(([url]) => url)).toEqual([
      `${CDN}/base-external.css`, `${CDN}/components.css`, FONT,
    ]);
    expect(result.assets).toBe(1);
    const css = await readFile(result.stylesheet, "utf8");
    expect(css.indexOf("base-external.css")).toBeLessThan(css.indexOf("components.css"));
    expect(css).toContain("Keep vendor attribution");
    expect(css).toContain("/*! Generated from");
    expect(css).toContain(LICENSE_TEXT);
    expect(css).toContain(embedded);
    expect(css).not.toContain(FONT);
    const urls = [...css.matchAll(/url\("(\.\/kui-assets\/[^\"]+)"\)/g)].map((match) => match[1]);
    expect(urls).toHaveLength(2);
    expect(urls[0]).toBe(urls[1]);
    expect(await readFile(path.join(options.outputDirectory, urls[0]))).toEqual(Buffer.from(FONT_BYTES));
    expect(await readFile(path.join(result.assetDirectory, "licenses/NOTICE.md"), "utf8")).toBe("Package notice: NOTICE.md");
    expect(await readFile(path.join(result.assetDirectory, "licenses/JetBrainsMono-OFL.txt"), "utf8")).toBe(LICENSE_TEXT);
    const manifest = JSON.parse(await readFile(path.join(result.assetDirectory, "manifest.json"), "utf8"));
    expect(manifest.stylesheets.map((stylesheet: { url: string }) => stylesheet.url)).toEqual([
      `${CDN}/base-external.css`, `${CDN}/components.css`,
    ]);
    expect(manifest.assets[0].url).toBe(FONT);
    expect(manifest.licenses.find((license: { filename: string }) => license.filename === "JetBrainsMono-OFL.txt").source).toBe(LICENSE_SOURCE);
  });

  it("keeps base before components even when components finishes downloading first", async () => {
    const options = await fixture();
    let releaseBase!: (response: Response) => void;
    const base = new Promise<Response>((resolve) => { releaseBase = resolve; });
    const stylesheetFetch = mockFetch("unused", ".components{color:green}");
    const fetchImpl = vi.fn(async (input: RequestInfo | URL) =>
      String(input).endsWith("base-external.css") ? base : stylesheetFetch(input)
    );
    const generation = generateFoundationsStyles({ ...options, fetchImpl });
    await vi.waitFor(() => expect(fetchImpl).toHaveBeenCalledTimes(2));
    releaseBase(new Response(".base{color:blue}"));
    const result = await generation;
    const css = await readFile(result.stylesheet, "utf8");
    expect(css.indexOf(".base{")).toBeLessThan(css.indexOf(".components{"));
  });

  it.each(["http", "empty", "markup", "timeout"])("fails generation on a %s download without replacing previous complete output", async (failure) => {
    const options = await fixture();
    await mkdir(options.outputDirectory);
    const previous = "/* previous complete output */";
    await writeFile(path.join(options.outputDirectory, "kui-styles.css"), previous);
    const fetchImpl = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      if (failure === "http") return new Response("Unavailable", { status: 503 });
      if (failure === "empty") return new Response("");
      if (failure === "markup") return new Response("<html>CDN error</html>");
      return new Promise<Response>((_resolve, reject) => {
        init!.signal!.addEventListener("abort", () => reject(init!.signal!.reason), { once: true });
      });
    });

    await expect(generateFoundationsStyles({ ...options, fetchImpl, timeoutMs: 5 })).rejects.toThrow();

    expect(await readFile(path.join(options.outputDirectory, "kui-styles.css"), "utf8")).toBe(previous);
    expect(await readdir(options.outputDirectory)).toEqual(["kui-styles.css"]);
  });

  it("fails when a font cannot be fetched or is a non-font response, before publishing CSS", async () => {
    const options = await fixture();
    const stylesheetFetch = mockFetch(`@font-face{src:url(${FONT})}`);
    for (const fontResponse of [
      new Response("Missing", { status: 404 }),
      new Response("<html>not a font</html>"),
    ]) {
      const fetchImpl = vi.fn(async (input: RequestInfo | URL) =>
        String(input) === FONT ? fontResponse : stylesheetFetch(input)
      );
      await expect(generateFoundationsStyles({ ...options, fetchImpl })).rejects.toThrow();
      await expect(readFile(path.join(options.outputDirectory, "kui-styles.css"))).rejects.toThrow();
    }
  });

  it.each(["missing", "empty", "markup"])("fails on a %s committed license without replacing complete output", async (failure) => {
    const options = await fixture();
    await mkdir(options.outputDirectory);
    const output = path.join(options.outputDirectory, "kui-styles.css");
    await writeFile(output, "previous complete output");
    if (failure === "missing") await rm(options.fontLicensePath);
    else await writeFile(options.fontLicensePath, failure === "empty" ? "" : "<html>not a license</html>");

    await expect(generateFoundationsStyles({ ...options, fetchImpl: mockFetch(".base{}") }))
      .rejects.toThrow(failure === "missing" ? /ENOENT/ : options.fontLicensePath);
    expect(await readFile(output, "utf8")).toBe("previous complete output");
    expect(await readdir(options.outputDirectory)).toEqual(["kui-styles.css"]);
  });

  describe("CDN hash lock", () => {
    const base = `@font-face{src:url('${FONT}')}`;
    const generate = (options: Awaited<ReturnType<typeof fixture>>, fetchImpl: ReturnType<typeof mockFetch>) =>
      generateFoundationsStyles({ ...options, force: true, fetchImpl });

    it("records only the installed version's hashes when asked to update", async () => {
      const options = await fixture();
      await writeFile(options.lockPath, JSON.stringify({ "0.0.1": { stylesheets: {}, assets: {} } }));
      await generate(options, mockFetch(base));
      const lock = JSON.parse(await readFile(options.lockPath, "utf8"));
      expect(Object.keys(lock)).toEqual([VERSION]);
      expect(Object.keys(lock[VERSION].stylesheets)).toEqual(["base-external.css", "components.css"]);
      expect(Object.keys(lock[VERSION].assets)).toEqual([FONT]);
    });

    it("accepts downloads that match the committed hashes", async () => {
      const options = await fixture();
      await generate(options, mockFetch(base));
      await expect(generate({ ...options, updateLock: false }, mockFetch(base))).resolves.toMatchObject({ version: VERSION });
    });

    it("rejects changed CDN content without replacing previous output", async () => {
      const options = await fixture();
      await generate(options, mockFetch(base));
      const output = path.join(options.outputDirectory, "kui-styles.css");
      const previous = await readFile(output, "utf8");
      const changed = mockFetch(base, ".nv-button{color:red}");
      await expect(generate({ ...options, updateLock: false }, changed))
        .rejects.toThrow(/stylesheet components\.css changed[\s\S]*npm run kui:update-lock/);
      expect(await readFile(output, "utf8")).toBe(previous);
    });

    it("rejects a changed font and an unlocked or unreferenced resource", async () => {
      const options = await fixture();
      await generate(options, mockFetch(base));
      const font = vi.fn(async (input: RequestInfo | URL) =>
        String(input) === FONT ? new Response(new Uint8Array(Buffer.from("wOF2other-font"))) : mockFetch(base)(input));
      await expect(generate({ ...options, updateLock: false }, font as ReturnType<typeof mockFetch>))
        .rejects.toThrow(`asset ${FONT} changed`);
      await expect(generate({ ...options, updateLock: false }, mockFetch(".base{}")))
        .rejects.toThrow(`locked asset ${FONT} was not referenced`);
      const second = "https://assets.example.test/fonts/bold.woff2";
      const extra = vi.fn(async (input: RequestInfo | URL) =>
        String(input) === second ? new Response(FONT_BYTES) : mockFetch(`${base} .b{src:url('${second}')}`)(input));
      await expect(generate({ ...options, updateLock: false }, extra as ReturnType<typeof mockFetch>))
        .rejects.toThrow(`unlocked asset ${second}`);
    });

    it("fails when the installed version has no locked hashes", async () => {
      const options = await fixture();
      await writeFile(options.lockPath, JSON.stringify({ "0.0.1": { stylesheets: {}, assets: {} } }));
      await expect(generate({ ...options, updateLock: false }, mockFetch(base)))
        .rejects.toThrow(`No locked hashes for Foundations ${VERSION}`);
      await expect(generate({ ...options, lockPath: path.join(path.dirname(options.lockPath), "missing.json"), updateLock: false }, mockFetch(base)))
        .rejects.toThrow(`No locked hashes for Foundations ${VERSION}`);
    });

    it.skipIf(process.getuid?.() === 0)("preserves CSS and the existing lock when lock writing is denied", async () => {
      const options = await fixture();
      const first = await generate(options, mockFetch(base));
      const previousCss = await readFile(first.stylesheet);
      const previousLock = await readFile(options.lockPath);
      await chmod(options.lockPath, 0o444);
      try {
        await expect(generate(options, mockFetch(base, ".changed{color:red}")))
          .rejects.toThrow(/EACCES/);
        expect(await readFile(first.stylesheet)).toEqual(previousCss);
        expect(await readFile(options.lockPath)).toEqual(previousLock);
      } finally {
        await chmod(options.lockPath, 0o644);
      }
    });

    it("restores the previous lock when CSS publication fails", async () => {
      const options = await fixture();
      const first = await generate(options, mockFetch(base));
      const previousLock = await readFile(options.lockPath);
      await rm(first.stylesheet);
      await mkdir(first.stylesheet);
      await expect(generate(options, mockFetch(base, ".changed{color:red}"))).rejects.toThrow();
      expect(await readFile(options.lockPath)).toEqual(previousLock);
      expect((await readdir(path.dirname(options.lockPath))).some((name) => name.startsWith(".kui-lock-"))).toBe(false);
    });
  });

  it("reuses verified output offline and lets force refresh CDN content", async () => {
    const options = await fixture();
    const first = await generateFoundationsStyles({ ...options, fetchImpl: mockFetch(`@font-face{src:url(${FONT})}`) });
    const offline = vi.fn(async () => { throw new Error("offline"); });
    const verified = { ...options, updateLock: false, fetchImpl: offline };
    await expect(generateFoundationsStyles(verified)).resolves.toEqual(first);
    expect(offline).not.toHaveBeenCalled();
    await expect(generateFoundationsStyles({ ...verified, force: true })).rejects.toThrow("offline");
  });

  it.each(["source", "asset", "manifest", "license", "lock"])("does not reuse output with a damaged %s", async (part) => {
    const options = await fixture();
    const first = await generateFoundationsStyles({ ...options, fetchImpl: mockFetch(`@font-face{src:url(${FONT})}`) });
    const manifestPath = path.join(first.assetDirectory, "manifest.json");
    const metadata = JSON.parse(await readFile(manifestPath, "utf8"));
    const targets = {
      source: path.join(first.assetDirectory, "sources/base-external.css"),
      asset: path.join(first.assetDirectory, metadata.assets[0].filename),
      manifest: manifestPath,
      license: path.join(first.assetDirectory, "licenses/NOTICE.md"),
      lock: options.lockPath,
    };
    await writeFile(targets[part as keyof typeof targets], part === "lock" ? "{}" : "damaged");
    const offline = vi.fn(async () => { throw new Error("offline"); });
    await expect(generateFoundationsStyles({ ...options, updateLock: false, fetchImpl: offline })).rejects.toThrow("offline");
    expect(offline).toHaveBeenCalled();
  });

  it("rebuilds damaged CSS from verified cached sources", async () => {
    const options = await fixture();
    const first = await generateFoundationsStyles({ ...options, fetchImpl: mockFetch(".base{}") });
    const expected = await readFile(first.stylesheet, "utf8");
    await writeFile(first.stylesheet, `${expected}\n.injected{color:red}`);
    const offline = vi.fn(async () => { throw new Error("offline"); });
    await generateFoundationsStyles({ ...options, updateLock: false, fetchImpl: offline });
    expect(await readFile(first.stylesheet, "utf8")).toBe(expected);
    expect(offline).not.toHaveBeenCalled();
  });

  it("does not publish the new stylesheet until its last resource is complete", async () => {
    const options = await fixture();
    await mkdir(options.outputDirectory);
    const output = path.join(options.outputDirectory, "kui-styles.css");
    await writeFile(output, "old complete stylesheet");
    let releaseFont!: (response: Response) => void;
    const font = new Promise<Response>((resolve) => { releaseFont = resolve; });
    const stylesheetFetch = mockFetch(`@font-face{src:url(${FONT})}`);
    const fetchImpl = vi.fn(async (input: RequestInfo | URL) =>
      String(input) === FONT ? font : stylesheetFetch(input)
    );
    const generation = generateFoundationsStyles({ ...options, fetchImpl });
    await vi.waitFor(() => expect(fetchImpl).toHaveBeenCalledTimes(3));
    expect(await readFile(output, "utf8")).toBe("old complete stylesheet");
    releaseFont(new Response(FONT_BYTES));
    const result = await generation;
    expect(await readFile(result.stylesheet, "utf8")).toContain(`@${VERSION}`);
    expect((await readdir(options.outputDirectory)).some((name) => name.startsWith(".kui-generation-"))).toBe(false);
  });

  it("resolves relative resource URLs without colliding query variants and preserves fragments", async () => {
    const options = await fixture();
    const base = '@font-face{src:url("fonts/face.woff2?variant=one#face")} @font-face{src:url(fonts/face.woff2?variant=two)} .text{content:"url(https://never-fetch.test/text)"}';
    const stylesheetFetch = mockFetch(base);
    const fetchImpl = vi.fn(async (input: RequestInfo | URL) =>
      String(input).includes("/fonts/face.woff2?") ? new Response(FONT_BYTES) : stylesheetFetch(input)
    );

    const result = await generateFoundationsStyles({ ...options, fetchImpl });

    expect(result.assets).toBe(2);
    expect(fetchImpl.mock.calls.map(([url]) => String(url))).toContain(`${CDN}/fonts/face.woff2?variant=one`);
    expect(fetchImpl.mock.calls.some(([url]) => String(url).includes("#face"))).toBe(false);
    const css = await readFile(result.stylesheet, "utf8");
    expect(css).toContain('.woff2#face")');
    expect(css).toContain('content:"url(https://never-fetch.test/text)"');
    const manifest = JSON.parse(await readFile(path.join(result.assetDirectory, "manifest.json"), "utf8"));
    expect(manifest.assets[0].filename).not.toBe(manifest.assets[1].filename);
  });

  it.each(['@import "nested.css";', '@IMPORT url("nested.css");'])("rejects unbundled nested imports: %s", async (base) => {
    const options = await fixture();
    await expect(generateFoundationsStyles({ ...options, fetchImpl: mockFetch(base) })).rejects.toThrow("Nested CSS @import");
  });

  it("generates reproducibly and detects corrupted existing assets instead of trusting a cache", async () => {
    const options = await fixture();
    const fetchImpl = mockFetch(`@font-face{src:url(${FONT})}`);
    const first = await generateFoundationsStyles({ ...options, fetchImpl });
    const expected = await readFile(first.stylesheet);
    const second = await generateFoundationsStyles({ ...options, fetchImpl });
    expect(second.assetDirectory).toBe(first.assetDirectory);
    expect(await readFile(second.stylesheet)).toEqual(expected);
    const manifest = JSON.parse(await readFile(path.join(second.assetDirectory, "manifest.json"), "utf8"));
    await writeFile(path.join(second.assetDirectory, manifest.assets[0].filename), "damaged font");
    await expect(generateFoundationsStyles({ ...options, fetchImpl })).rejects.toThrow("Generated Foundations asset is inconsistent");
    expect(await readFile(second.stylesheet)).toEqual(expected);
  });
});
