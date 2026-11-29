// device-model.js — Gemini Nano on the visitor's computer, through Firebase AI Logic.
// Added by agentic-web. See README.md in this folder.
//
// The only runtime file that touches Firebase. Chrome on a desktop computer can run Gemini
// Nano; other browsers cannot, and this file then reports "unavailable".
//
// Two modes:
// - "device" (the visitor's own questions): ONLY_ON_DEVICE. Nothing is sent to Firebase's or
//   Google's cloud, so no key, cost or App Check is involved.
// - "hybrid" (the page's preset examples only, never the visitor's own words): PREFER_ON_DEVICE,
//   so Gemini Nano answers where it can and Gemini in Google's cloud otherwise, through the
//   site's free Firebase project, protected by App Check (reCAPTCHA). It uses its own
//   Firebase app, so App Check and reCAPTCHA are loaded only when this mode is used.
// The Firebase library is loaded only when a visitor uses one of these choices.

// The router value that selects this model. It is not a URL and never receives a key.
export const ON_DEVICE_ROUTER = "on-device:gemini-nano";

// The manifest's cloud example settings (model and App Check key), or null when it offers none.
export function cloudExampleConfig(manifest) {
  const config = onDeviceConfig(manifest);
  const cloud = config?.cloud_example;
  return cloud && cloud.model && cloud.app_check_site_key ? cloud : null;
}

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

// A cloud answer for one of the page's examples gets at most this long. App Check waits for Google's
// reCAPTCHA, which some browsers and extensions block; without a limit the page would wait for minutes.
export const CLOUD_TIMEOUT_MS = 30_000;

// What went wrong with a cloud example, in the reader's words (they gave no key, so key advice is wrong).
export function cloudExampleError(error) {
  const raw = String(error?.message || error || "");
  let message;
  if (error === "timeout" || /appcheck|app check|recaptcha/i.test(raw)) {
    message = "Gemini in the cloud could not be reached from this browser. Something may be blocking Google's reCAPTCHA, such as a browser extension. Try another browser, or add your own AI key.";
  } else if (/\b429\b|quota|resource.?exhausted|rate limit/i.test(raw)) {
    message = "Today's free cloud examples are used up. Try again later, or add your own AI key.";
  } else {
    message = "Gemini in the cloud could not answer this example just now. Try again in a minute, or add your own AI key.";
  }
  const wrapped = new Error(message);
  wrapped.code = "CLOUD_EXAMPLE_UNAVAILABLE";
  return wrapped;
}

async function cloudCall(promise, timeoutMs = CLOUD_TIMEOUT_MS) {
  let timer;
  try {
    return await Promise.race([
      promise,
      new Promise((_resolve, reject) => { timer = setTimeout(() => reject("timeout"), timeoutMs); }),
    ]);
  } catch (error) {
    throw cloudExampleError(error);
  } finally {
    clearTimeout(timer);
  }
}

export class DeviceModel {
  /**
   * :param config: The manifest's `llm_router.on_device` block.
   * :param loadLibrary: Returns the Firebase module; tests pass a fake.
   */
  constructor(config, { loadLibrary, mode = "device" } = {}) {
    this.config = config;
    this.mode = mode === "hybrid" ? "hybrid" : "device";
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
      if (this.mode === "hybrid") {
        const cloud = this.config.cloud_example;
        if (!cloud?.model || !cloud?.app_check_site_key) throw new Error("This site offers no cloud example.");
        const app = this.fb.initializeApp(this.config.firebase, "open-alvary-hybrid");
        // App Check first: Firebase AI Logic refuses cloud requests without a valid token.
        // reCAPTCHA Enterprise is the provider Firebase AI Logic documents for the web; v3 also works with
        // App Check. The manifest says which key it gives.
        const Provider = cloud.app_check_provider === "recaptcha-enterprise"
          ? this.fb.ReCaptchaEnterpriseProvider
          : this.fb.ReCaptchaV3Provider;
        this.fb.initializeAppCheck(app, {
          provider: new Provider(cloud.app_check_site_key),
          isTokenAutoRefreshEnabled: true,
        });
        this.ai = this.fb.getAI(app, { backend: new this.fb.GoogleAIBackend(), useLimitedUseAppCheckTokens: true });
      } else {
        const app = this.fb.initializeApp(this.config.firebase, "open-alvary-on-device");
        this.ai = this.fb.getAI(app, { backend: new this.fb.GoogleAIBackend() });
      }
    }
    const onDeviceParams = { createOptions: LANGUAGES };
    if (schema) onDeviceParams.promptOptions = { responseConstraint: schema };
    const params = { mode: this.fb.InferenceMode.ONLY_ON_DEVICE, onDeviceParams };
    if (this.mode === "hybrid") {
      params.mode = this.fb.InferenceMode.PREFER_ON_DEVICE;
      const generationConfig = { temperature: 0.2 };
      if (schema) Object.assign(generationConfig, { responseMimeType: "application/json", responseJsonSchema: schema });
      params.inCloudParams = { model: this.config.cloud_example.model, generationConfig };
    }
    const model = this.fb.getGenerativeModel(this.ai, params);
    this.models.set(key, model);
    return model;
  }

  /**
   * Make sure the model is on this computer, downloading it once if needed. Chrome allows
   * the download only after the visitor has clicked or typed on the page.
   * :param onProgress: Called with a number from 0 to 1 while the model downloads.
   */
  async prepare(onProgress) {
    // In hybrid mode Firebase uses Gemini Nano only if it is already here, and the cloud otherwise:
    // nothing is downloaded.
    if (this.mode === "hybrid") return this._model();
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
    const result = this.mode === "hybrid"
      ? await cloudCall(model.generateContent(prompt))
      : await model.generateContent(prompt);
    const text = result.response.text();
    try {
      return JSON.parse(text);
    } catch {
      throw new Error(this.mode === "hybrid"
        ? "The AI model did not return a readable answer. Try the example again."
        : "The on-device model did not return a readable answer. Ask again, or use your own key in AI model settings.");
    }
  }
}
