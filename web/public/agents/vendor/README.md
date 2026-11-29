# Vendored libraries

`firebase-ai.js`: Firebase JS SDK 13.3.0 (`firebase` on npm, published 11 November 2026), the `app`
and `ai` parts only, bundled into one ES module so the Law check page loads scripts from its own
site (its security policy allows no other). Apache License 2.0; the licence notices are kept at the
end of the file. Used by `../runtime/device-model.js` for Gemini Nano on the visitor's computer.

SHA-256: `5d44f0cd8e9155d6b61875b5455452013d49cba2c76c13f245fbd52df152dc36`

To rebuild (from an empty folder, then copy `out/firebase-ai.js` here and update the version and hash):

```sh
npm install --ignore-scripts firebase@13.3.0
cat > entry.js <<'JS'
export { initializeApp } from "@firebase/app";
export { getAI, getGenerativeModel, GoogleAIBackend, InferenceMode } from "@firebase/ai";
JS
npx esbuild@0.25.12 entry.js --bundle --format=esm --platform=browser --minify --legal-comments=eof --outfile=out/firebase-ai.js
shasum -a 256 out/firebase-ai.js
```
