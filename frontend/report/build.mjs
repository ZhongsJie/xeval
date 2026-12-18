import { build } from "esbuild";
import { readFile, mkdir, writeFile, readdir, rm } from "node:fs/promises";
import { fileURLToPath } from "node:url";
const root = fileURLToPath(new URL("../../", import.meta.url));
const output = root + "src/xeval/viewer/static/";
const result = await build({
  entryPoints: [fileURLToPath(new URL("./src/app.tsx", import.meta.url))],
  bundle: true,
  write: false,
  minify: true,
  format: "iife",
  target: ["es2022"],
  jsx: "automatic",
  jsxImportSource: "react",
  outfile: output + "dashboard.js",
  external: ["/inter-latin.woff2"],
  legalComments: "eof",
  metafile: true,
});
const assets = [
  ...result.outputFiles.map((file) => ({
    path: file.path,
    contents: file.contents,
  })),
  {
    path: output + "inter-latin.woff2",
    contents: await readFile(
      new URL(
        "./node_modules/@fontsource-variable/inter/files/inter-latin-wght-normal.woff2",
        import.meta.url,
      ),
    ),
  },
];
const notices = await Promise.all(
  [
    "react",
    "react-dom",
    "scheduler",
    "@tanstack/table-core",
    "@fontsource-variable/inter",
  ].map(
    async (name) =>
      name +
      "\n" +
      (await readFile(
        new URL("./node_modules/" + name + "/LICENSE", import.meta.url),
        "utf8",
      )),
  ),
);
assets.push({
  path: output + "THIRD_PARTY_LICENSES.txt",
  contents: Buffer.from(notices.join("\n\n")),
});
await mkdir(output, { recursive: true });
const expectedNames = new Set([
  "index.html",
  ...assets.map((asset) => asset.path.slice(output.length)),
]);
const obsoleteNames = (await readdir(output)).filter(
  (name) => !expectedNames.has(name),
);
if (process.argv.includes("--check")) {
  if (obsoleteNames.length)
    throw new Error("Unexpected report assets: " + obsoleteNames.join(", "));
  for (const asset of assets) {
    if (
      !Buffer.from(await readFile(asset.path)).equals(
        Buffer.from(asset.contents),
      )
    )
      throw new Error("Stale report asset: " + asset.path);
  }
  console.log("Report assets match their sources.");
} else {
  for (const name of obsoleteNames)
    await rm(output + name, { recursive: true, force: true });
  for (const asset of assets) await writeFile(asset.path, asset.contents);
  console.log("Built dashboard.js, dashboard.css and local Inter font.");
}
