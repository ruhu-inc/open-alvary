# Vendored libraries

`firebase-ai.js`: Firebase JS SDK 13.3.0 (`firebase` on npm, published 11 November 2026), the `app`,
`ai` and `app-check` parts only, bundled into one ES module so the Law check page loads scripts from its own
site (its security policy allows no other). Apache License 2.0; the licence notices are kept at the
end of the file. Used by `../runtime/device-model.js` for Gemini Nano on the visitor's computer and, for the page's
preset examples only, Gemini in the cloud with App Check (reCAPTCHA v3 or Enterprise).

SHA-256: `60a39ab0fb20903c33b9bd1fc2c239899d774833cf4b01cdd129e03a188fdf30`

To rebuild (from an empty folder, then copy `out/firebase-ai.js` here and update the version and hash):

```sh
npm install --ignore-scripts firebase@13.3.0
cat > entry.js <<'JS'
export { initializeApp } from "@firebase/app";
export { getAI, getGenerativeModel, GoogleAIBackend, InferenceMode } from "@firebase/ai";
export { initializeAppCheck, ReCaptchaV3Provider, ReCaptchaEnterpriseProvider } from "@firebase/app-check";
JS
npx esbuild@0.25.12 entry.js --bundle --format=esm --platform=browser --minify --legal-comments=eof --outfile=out/firebase-ai.js
shasum -a 256 out/firebase-ai.js
```
