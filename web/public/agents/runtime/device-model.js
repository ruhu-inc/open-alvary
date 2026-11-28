// device-model.js — Gemini Nano on the visitor's computer, through Firebase AI Logic.
// Added by agentic-web. See README.md in this folder.
//
// The only runtime file that touches Firebase. Chrome on a desktop computer can run Gemini
// Nano; other browsers cannot, and this file then reports "unavailable". The model runs in
// ONLY_ON_DEVICE mode: nothing is sent to Firebase's or Google's cloud, so no key, cost or
// App Check is involved. The Firebase library is loaded only when a visitor uses this choice.

// The router value that selects this model. It is not a URL and never receives a key.
export const ON_DEVICE_ROUTER = "on-device:gemini-nano";

const LANGUAGES = {
  expectedInputs: [{ type: "text", languages: ["en"] }],
  expectedOutputs: [{ type: "text", languages: ["en"] }],
};

// The manifest's on-device settings, or null when the site offers none.
export function onDeviceConfig(manifest) {
  const config = manifest?.llm_router?.on_device;
  return config && config.provider === "firebase" && config.firebase ? config : null;
}

export function isOnDeviceRouter(router) {
  return String(router || "").trim() === ON_DEVICE_ROUTER;
}

/**
 * Whether this browser can run Gemini Nano: "available" (ready now), "downloadable" or
 * "downloading" (needs a one-time download the visitor starts), or "unavailable".
 * Uses Chrome's own check, so it loads no library.
 */
export async function deviceModelStatus(globalScope = globalThis) {
  const api = globalScope.LanguageModel;
  if (!api || typeof api.availability !== "function") return "unavailable";
  try {
    const status = await api.availability(LANGUAGES);
    return ["available", "downloadable", "downloading"].includes(status) ? status : "unavailable";
  } catch {
    return "unavailable";
  }
}

export class DeviceModel {
  /**
   * :param config: The manifest's `llm_router.on_device` block.
   * :param loadLibrary: Returns the Firebase module; tests pass a fake.
   */
  constructor(config, { loadLibrary } = {}) {
    this.config = config;
    this.loadLibrary = loadLibrary
      || (() => import(new URL(config.library || "../vendor/firebase-ai.js", import.meta.url).href));
    this.fb = null;
    this.ai = null;
    this.models = new Map();
    this.ready = null;
  }

  // One Firebase model per response format, built on first use.
  async _model(schema = null) {
    const key = schema ? JSON.stringify(schema) : "";
    if (this.models.has(key)) return this.models.get(key);
    if (!this.fb) {
      this.fb = await this.loadLibrary();
      const app = this.fb.initializeApp(this.config.firebase, "open-alvary-on-device");
      this.ai = this.fb.getAI(app, { backend: new this.fb.GoogleAIBackend() });
    }
    const onDeviceParams = { createOptions: LANGUAGES };
    if (schema) onDeviceParams.promptOptions = { responseConstraint: schema };
    const model = this.fb.getGenerativeModel(this.ai, { mode: this.fb.InferenceMode.ONLY_ON_DEVICE, onDeviceParams });
    this.models.set(key, model);
    return model;
  }

  /**
   * Make sure the model is on this computer, downloading it once if needed. Chrome allows
   * the download only after the visitor has clicked or typed on the page.
   * :param onProgress: Called with a number from 0 to 1 while the model downloads.
   */
  async prepare(onProgress) {
    if (!this.ready) {
      this.ready = (async () => {
        const model = await this._model();
        await model.initializeDeviceModel((value) => onProgress?.(value));
      })();
      this.ready.catch(() => { this.ready = null; });
    }
    return this.ready;
  }

  /**
   * Ask the model for JSON that fits `schema`, and parse it.
   * :return: The parsed object; throws when the reply is not that JSON.
   */
  async generateJson(prompt, schema) {
    await this.prepare();
    const model = await this._model(schema);
    const result = await model.generateContent(prompt);
    const text = result.response.text();
    try {
      return JSON.parse(text);
    } catch {
      throw new Error("The on-device model did not return a readable answer. Ask again, or use your own key in AI model settings.");
    }
  }
}
