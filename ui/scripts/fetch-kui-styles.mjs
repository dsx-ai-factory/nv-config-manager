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
import { createHash } from "node:crypto";
import { constants } from "node:fs";
import { access, mkdir, mkdtemp, readFile, rename, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import postcss from "postcss";

const require = createRequire(import.meta.url);
const OUTPUT_DIRECTORY = fileURLToPath(new URL("../src/generated/", import.meta.url));
const STYLESHEETS = ["base-external.css", "components.css"];
const PACKAGE_NOTICES = ["LICENSE.md", "LICENSES.txt", "NOTICE.md"];
// Committed copy of https://github.com/JetBrains/JetBrainsMono/blob/61cf0cedc2d9d29efcab968e97707d6899133e68/OFL.txt
// Kept in the repository so builds need no network access to GitHub.
const FONT_LICENSE_PATH = fileURLToPath(new URL("./JetBrainsMono-OFL.txt", import.meta.url));
const LOCK_PATH = fileURLToPath(new URL("./kui-assets.lock.json", import.meta.url));
const LOCK_COMMAND = "npm run kui:update-lock";
const FONT_LICENSE_SOURCE = "ui/scripts/JetBrainsMono-OFL.txt";
const digest = (bytes) => createHash("sha256").update(bytes).digest("hex");

/** Read CSS URL tokens without treating quoted content or comments as resources. */
function resourceReferences(value) {
  const references = [];
  for (let index = 0; index < value.length;) {
    const char = value[index];
    if (value.startsWith("/*", index)) {
      const end = value.indexOf("*/", index + 2);
      if (end === -1) throw new Error("Unterminated CSS comment");
      index = end + 2;
    } else if (char === '"' || char === "'") {
      const quote = char;
      for (index++; index < value.length; index++) {
        if (value[index] === "\\") index++;
        else if (value[index] === quote) { index++; break; }
      }
    } else if (value.slice(index, index + 4).toLowerCase() === "url(" &&
      (index === 0 || !/[\w-]/.test(value[index - 1]))) {
      const start = index;
      index += 4;
      while (/\s/.test(value[index] ?? "") && index < value.length) index++;
      const quote = value[index] === '"' || value[index] === "'" ? value[index++] : null;
      const contentStart = index;
      for (; index < value.length; index++) {
        if (value[index] === "\\") index++;
        else if (value[index] === (quote ?? ")")) break;
      }
      if (index >= value.length) throw new Error("Unterminated CSS URL");
      const content = value.slice(contentStart, index).trim();
      if (quote) {
        index++;
        while (/\s/.test(value[index] ?? "") && index < value.length) index++;
        if (value[index] !== ")") throw new Error("Invalid quoted CSS URL");
      }
      index++;
      const reference = content.replace(/\\(?:([\da-f]{1,6})\s?|([\s\S]))/gi,
        (_, hex, escaped) => hex ? String.fromCodePoint(Number.parseInt(hex, 16)) : escaped);
      references.push({ start, end: index, reference });
    } else index++;
  }
  return references;
}

async function download(url, fetchImpl, timeoutMs) {
  let response;
  try {
    response = await fetchImpl(url, { signal: AbortSignal.timeout(timeoutMs) });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const bytes = Buffer.from(await response.arrayBuffer());
    if (bytes.length === 0) throw new Error("empty response");
    return { bytes, contentType: response.headers.get("content-type") };
  } catch (error) {
    throw new Error(`Unable to download ${url}: ${error.message}`, { cause: error });
  }
}

async function readLock(lockPath) {
  try {
    return JSON.parse(await readFile(lockPath, "utf8"));
  } catch (error) {
    if (error.code === "ENOENT") return {};
    throw new Error(`Unable to read ${lockPath}: ${error.message}`, { cause: error });
  }
}

function lockMismatches(expected, actual) {
  const problems = [];
  for (const [group, label] of [["stylesheets", "stylesheet"], ["assets", "asset"]]) {
    const wanted = expected?.[group] ?? {};
    const found = actual[group];
    for (const [key, hash] of Object.entries(found)) {
      if (!(key in wanted)) problems.push(`unlocked ${label} ${key}`);
      else if (wanted[key] !== hash) problems.push(`${label} ${key} changed (expected ${wanted[key]}, received ${hash})`);
    }
    for (const key of Object.keys(wanted)) {
      if (!(key in found)) problems.push(`locked ${label} ${key} was not referenced`);
    }
  }
  return problems;
}

async function cachedDownloads(outputDirectory, name, version, lock, notices) {
  try {
    const css = await readFile(path.join(outputDirectory, "kui-styles.css"), "utf8");
    if (!css.startsWith(`/*! Generated from ${name}@${version}. Do not edit.`)) return;
    const directory = css.match(/Source hashes, resource provenance, and license notices: \.\/kui-assets\/([\w.+-]+)\/manifest\.json/)[1];
    const assetDirectory = path.join(outputDirectory, "kui-assets", directory);
    const metadata = JSON.parse(await readFile(path.join(assetDirectory, "manifest.json"), "utf8"));
    if (metadata.package !== name || metadata.version !== version ||
      directory !== `${version}-${digest(JSON.stringify(metadata)).slice(0, 16)}`) return;
    const actualLock = {
      stylesheets: Object.fromEntries(metadata.stylesheets.map(({ filename, sha256 }) => [filename, sha256])),
      assets: Object.fromEntries(metadata.assets.map(({ url, sha256 }) => [url, sha256])),
    };
    if (!lock || lockMismatches(lock, actualLock).length ||
      metadata.stylesheets.length !== STYLESHEETS.length ||
      metadata.licenses.length !== notices.length) return;
    const downloads = new Map();
    for (const [index, filename] of STYLESHEETS.entries()) {
      const source = metadata.stylesheets[index];
      const url = `https://webassets.nvidia.com/kaizen-ui-foundations/${version}/${filename}`;
      if (source.filename !== filename || source.url !== url) return;
      const bytes = await readFile(path.join(assetDirectory, "sources", filename));
      if (digest(bytes) !== source.sha256 || bytes.length !== source.bytes) return;
      downloads.set(url, { bytes, contentType: "text/css" });
    }
    for (const asset of metadata.assets) {
      if (path.basename(asset.filename) !== asset.filename) return;
      const bytes = await readFile(path.join(assetDirectory, asset.filename));
      if (digest(bytes) !== asset.sha256 || bytes.length !== asset.bytes) return;
      downloads.set(asset.url, { bytes, contentType: asset.contentType });
    }
    for (const [index, notice] of notices.entries()) {
      const license = metadata.licenses[index];
      if (license.filename !== notice.filename || license.sha256 !== digest(notice.bytes) ||
        !(await readFile(path.join(assetDirectory, "licenses", notice.filename))).equals(notice.bytes)) return;
    }
    return { css, downloads };
  } catch {
    // Incomplete or older output is regenerated using the normal download path.
    return;
  }
}

/**
 * Publish the installed Foundations version's CSS only after every local asset is
 * complete. Older content-addressed assets remain valid for already-served CSS.
 * A failed generation rejects and leaves the prior complete output untouched.
 */
export async function generateFoundationsStyles({
  packageJsonPath = require.resolve("@nvidia/foundations-react-core/package.json"),
  outputDirectory = OUTPUT_DIRECTORY,
  fontLicensePath = FONT_LICENSE_PATH,
  lockPath = LOCK_PATH,
  updateLock = false,
  force = false,
  fetchImpl = globalThis.fetch,
  timeoutMs = 30_000,
} = {}) {
  const { name, version } = JSON.parse(await readFile(packageJsonPath, "utf8"));
  if (name !== "@nvidia/foundations-react-core" ||
    !/^\d+\.\d+\.\d+(?:-[\da-z.-]+)?(?:\+[\da-z.-]+)?$/i.test(version)) {
    throw new Error("Expected an installed @nvidia/foundations-react-core package with an exact version");
  }
  const cdn = `https://webassets.nvidia.com/kaizen-ui-foundations/${version}`;
  const notices = await Promise.all(PACKAGE_NOTICES.map(async (filename) => ({
    filename, bytes: await readFile(path.join(path.dirname(packageJsonPath), filename)),
  })));
  const fontLicense = await readFile(fontLicensePath);
  const licenseText = fontLicense.toString("utf8");
  if (!licenseText.includes("Copyright 2020 The JetBrains Mono Project Authors") ||
    !licenseText.includes("SIL OPEN FONT LICENSE Version 1.1")) {
    throw new Error(`Expected the JetBrains Mono copyright and OFL license in ${fontLicensePath}`);
  }
  notices.push({ filename: "JetBrainsMono-OFL.txt", bytes: fontLicense });
  const lock = await readLock(lockPath);
  const cached = !force && !updateLock
    ? await cachedDownloads(outputDirectory, name, version, lock[version], notices)
    : undefined;
  const fetchSource = cached
    ? async (url) => {
      const resource = cached.downloads.get(url);
      if (!resource) throw new Error(`Missing cached Foundations resource: ${url}`);
      return new Response(resource.bytes, { headers: { "content-type": resource.contentType } });
    }
    : fetchImpl;
  const stylesheets = await Promise.all(STYLESHEETS.map(async (filename) => {
      const url = `${cdn}/${filename}`;
      const { bytes } = await download(url, fetchSource, timeoutMs);
      const css = bytes.toString("utf8");
      if (/^\s*</.test(css)) throw new Error(`Expected CSS, received markup from ${url}`);
      const root = postcss.parse(css, { from: url });
      root.walkAtRules((rule) => {
        if (rule.name.toLowerCase() === "import") {
          throw new Error(`Nested CSS @import in ${url} must be explicitly bundled before upgrading`);
        }
      });
      return { filename, url, bytes, root, fields: [] };
    }));

  const assets = new Map();
  for (const stylesheet of stylesheets) {
    stylesheet.root.walk((node) => {
      const property = node.type === "decl" ? "value" : node.type === "atrule" ? "params" : null;
      if (!property) return;
      const references = resourceReferences(node[property]);
      const field = { node, property, references: [] };
      for (const reference of references) {
        if (!reference.reference || /^(?:data:|#)/i.test(reference.reference)) continue;
        const url = new URL(reference.reference, stylesheet.url);
        if (url.protocol !== "https:") throw new Error(`Unsupported CSS resource protocol: ${url.protocol}`);
        const fragment = url.hash;
        url.hash = "";
        const source = url.href;
        if (!assets.has(source)) {
          const basename = path.posix.basename(url.pathname).replace(/[^\w.-]/g, "_") || "asset";
          assets.set(source, { url: source, filename: `${digest(source).slice(0, 12)}-${basename}` });
        }
        field.references.push({ ...reference, asset: assets.get(source), fragment });
      }
      if (field.references.length) stylesheet.fields.push(field);
    });
  }

  await Promise.all([...assets.values()].map(async (asset) => {
    const { bytes, contentType } = await download(asset.url, fetchSource, timeoutMs);
    if (new URL(asset.url).pathname.toLowerCase().endsWith(".woff2") && bytes.subarray(0, 4).toString() !== "wOF2") {
      throw new Error(`Expected a WOFF2 font from ${asset.url}`);
    }
    Object.assign(asset, { bytes, contentType, sha256: digest(bytes) });
  }));

  // CDN bytes must match the committed hashes before anything is published, so a
  // changed upstream file cannot silently alter the shipped CSS or fonts.
  const actualLock = {
    stylesheets: Object.fromEntries(stylesheets.map(({ filename, bytes }) => [filename, digest(bytes)])),
    assets: Object.fromEntries([...assets.values()].map(({ url, sha256 }) => [url, sha256])),
  };
  if (!updateLock) {
    if (!lock[version]) {
      throw new Error(`No locked hashes for Foundations ${version} in ${lockPath}. Review the new CDN files, then run \`${LOCK_COMMAND}\``);
    }
    const problems = lockMismatches(lock[version], actualLock);
    if (problems.length) {
      throw new Error(`Foundations ${version} CDN files do not match ${lockPath}:\n  ${problems.join("\n  ")}\nIf this change is expected, review it and run \`${LOCK_COMMAND}\``);
    }
  }

  const metadata = {
    formatVersion: 2,
    package: name, version,
    stylesheets: stylesheets.map(({ filename, url, bytes }) => ({ filename, url, sha256: digest(bytes), bytes: bytes.length })),
    assets: [...assets.values()].map(({ url, filename, contentType, sha256, bytes }) => ({
      url, filename, contentType, sha256, bytes: bytes.length,
    })),
    licenses: notices.map(({ filename, bytes }) => ({
      filename, sha256: digest(bytes),
      source: filename === "JetBrainsMono-OFL.txt" ? FONT_LICENSE_SOURCE : `${name}@${version}/${filename}`,
    })),
  };
  const assetDirectoryName = `${version}-${digest(JSON.stringify(metadata)).slice(0, 16)}`;
  const relativeAssets = `./kui-assets/${assetDirectoryName}`;
  for (const stylesheet of stylesheets) {
    for (const { node, property, references } of stylesheet.fields) {
      let value = node[property];
      for (const reference of references.toReversed()) {
        value = value.slice(0, reference.start) +
          `url("${relativeAssets}/${reference.asset.filename}${reference.fragment}")` + value.slice(reference.end);
      }
      node[property] = value;
    }
  }
  const css = [
    `/*! Generated from ${name}@${version}. Do not edit.`,
    ...stylesheets.map(({ url }) => ` * Source: ${url}`),
    ` * Source hashes, resource provenance, and license notices: ${relativeAssets}/manifest.json and licenses/.`,
    // Keep notices in the emitted CSS as well as beside the generated assets:
    // production bundlers need not copy files referenced only by comments.
    ...notices.map(({ filename, bytes }) => ` * ${filename}\n${bytes.toString("utf8").replaceAll("*/", "* /")}`),
    " */",
    ...stylesheets.map(({ url, root }) => `/* Source: ${url} */\n${root.toString()}`),
  ].join("\n\n") + "\n";

  const destination = path.join(outputDirectory, "kui-assets", assetDirectoryName);
  const result = { version, stylesheets: STYLESHEETS, assets: assets.size, assetDirectory: destination,
    stylesheet: path.join(outputDirectory, "kui-styles.css") };
  if (cached?.css === css) return result;

  await mkdir(outputDirectory, { recursive: true });
  const staging = await mkdtemp(path.join(outputDirectory, ".kui-generation-"));
  try {
    const stageAssets = path.join(staging, "assets");
    await mkdir(path.join(stageAssets, "licenses"), { recursive: true });
    await mkdir(path.join(stageAssets, "sources"));
    const files = [
      ...stylesheets.map(({ filename, bytes }) => ({ filename: `sources/${filename}`, bytes })),
      ...[...assets.values()].map(({ filename, bytes }) => ({ filename, bytes })),
      ...notices.map(({ filename, bytes }) => ({ filename: `licenses/${filename}`, bytes })),
      { filename: "manifest.json", bytes: Buffer.from(JSON.stringify(metadata, null, 2) + "\n") },
    ];
    await Promise.all(files.map(({ filename, bytes }) => writeFile(path.join(stageAssets, filename), bytes)));
    await mkdir(path.dirname(destination), { recursive: true });
    try { await rename(stageAssets, destination); }
    catch (error) {
      if (error.code !== "EEXIST" && error.code !== "ENOTEMPTY") throw error;
      // Repeated generation must not trust a damaged prior asset directory.
      for (const { filename, bytes } of files) {
        if (!(await readFile(path.join(destination, filename))).equals(bytes)) {
          throw new Error(`Generated Foundations asset is inconsistent: ${filename}`);
        }
      }
    }
    const stagedCss = path.join(staging, "kui-styles.css");
    await writeFile(stagedCss, css);
    if (updateLock) {
      let previousLock;
      try {
        previousLock = await readFile(lockPath);
        await access(lockPath, constants.W_OK);
      } catch (error) {
        if (error.code !== "ENOENT") throw error;
      }
      const lockStaging = await mkdtemp(path.join(path.dirname(lockPath), ".kui-lock-"));
      try {
        const nextLock = path.join(lockStaging, "next.json");
        const backupLock = path.join(lockStaging, "previous.json");
        if (previousLock) await writeFile(backupLock, previousLock);
        // Only the installed version is tracked; older entries would never be checked.
        await writeFile(nextLock, JSON.stringify({ [version]: actualLock }, null, 2) + "\n");
        await rename(nextLock, lockPath);
        try {
          await rename(stagedCss, result.stylesheet);
        } catch (error) {
          if (previousLock) await rename(backupLock, lockPath);
          else await rm(lockPath);
          throw error;
        }
      } finally { await rm(lockStaging, { recursive: true, force: true }); }
    } else {
      await rename(stagedCss, result.stylesheet);
    }
    return result;
  } finally { await rm(staging, { recursive: true, force: true }); }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  const updateLock = process.argv.includes("--update-lock");
  if (updateLock && process.env.CI) {
    console.error("Refusing to update scripts/kui-assets.lock.json in CI; update it locally and commit the reviewed change");
    process.exit(1);
  }
  generateFoundationsStyles({ updateLock, force: process.argv.includes("--force") }).then((result) => {
    console.log(`Generated Foundations ${result.version}: ${result.stylesheets.length} stylesheets, ${result.assets} local assets`);
  }).catch((error) => {
    console.error(`Foundations stylesheet generation failed: ${error.message}`);
    process.exitCode = 1;
  });
}
