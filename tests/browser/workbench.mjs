// Every browser check of the review workbench and of the dated reader, each against its own freshly started,
// disposable server on a free loopback port: no check can meet another's data, or a server a person has open.
//   node workbench.mjs [name …]        only the checks whose name contains one of these
// WORKBENCH_PYTHON runs the servers (default "python"), WORKBENCH_BROWSERS names the browsers (default "chromium").
import { spawn } from "node:child_process";
import { createServer } from "node:net";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const CHECKS = [
  // check, its server (a file, or a module of the package), and whether it opens its browsers itself
  ["quality-structure-review", "tests/structure_ui_server"],
  ["quality-structure-review-size", "tests/structure_ui_server"],
  ["quality-workbench", "tests/structure_ui_server"],
  ["quality-screen-links", "tests/structure_ui_server"],
  ["quality-languages", "tests/languages_ui_server"],
  ["quality-lineage", "tests/lineage_ui_server"],
  ["quality-series", "tests/series_ui_server"],
  ["quality-identity", "tests/identity_ui_server"],
  ["quality-approval", "tests/dated_workbench_ui_server"],
  ["quality-since-approval", "tests/dated_workbench_ui_server"],
  ["quality-dated-workbench", "tests/dated_workbench_ui_server"],
  ["quality-names", "tests/dated_workbench_ui_server"],
  ["quality-walk", "tests/dated_workbench_ui_server"],
  ["quality-review-by-hand", "tests/dated_workbench_ui_server"],
  ["quality-phone", "tests/dated_workbench_ui_server"],
  ["quality-answers", "tests/dated_workbench_ui_server"],
  ["quality-amending-words", "tests/dated_workbench_ui_server"],
  ["quality-amendment-chains", "tests/chains_ui_server"],
  ["quality-case-law", "tests/findings_ui_server"],
  ["quality-dated", "tests/dated_ui_server", true],
  ["quality-divided", "tests/divided_ui_server", true],
  ["quality-reader", "demo.quality.reader", true],
];
const AT_ONCE = Number(process.env.WORKBENCH_AT_ONCE || 4), LIMIT = 180_000;
const here = dirname(fileURLToPath(import.meta.url)), root = dirname(dirname(here));
const wanted = process.argv.slice(2), engines = (process.env.WORKBENCH_BROWSERS || "chromium").split(",");
const runs = CHECKS.filter(([check]) => !wanted.length || wanted.some((w) => check.includes(w)))
  .flatMap(([check, server, all]) => (all ? [""] : engines).map((engine) => ({ check, server, engine })));

const freePort = () => new Promise((resolve, reject) => {
  const probe = createServer().once("error", reject).listen(0, "127.0.0.1", () => {
    const { port } = probe.address();
    probe.close(() => resolve(port));
  });
});
const started = (command, args, options) => {
  const child = spawn(command, args, { stdio: ["ignore", "pipe", "pipe"], ...options });
  let said = "";
  for (const stream of [child.stdout, child.stderr]) stream.on("data", (chunk) => { said = (said + chunk).slice(-6000); });
  const ended = new Promise((resolve) => child.once("error", (error) => { said += error.message; resolve(1); }).once("close", (code) => resolve(code ?? 1)));
  return { child, ended, said: () => said };
};

async function run({ check, server, engine }) {
  const port = await freePort(), origin = `http://127.0.0.1:${port}`, began = Date.now();
  const env = { ...process.env, UI_PORT: String(port), WORKBENCH_ORIGIN: origin, PYTHONPATH: root, ...(engine && { WORKBENCH_BROWSER: engine }) };
  const service = started(process.env.WORKBENCH_PYTHON || "python", server.includes("/") ? [join(root, server + ".py")] : ["-m", server], { cwd: root, env });
  let over = false;
  service.ended.then(() => { over = true; });
  try {
    while (!(await fetch(origin).then(() => true, () => false))) {
      if (over || Date.now() - began > 60_000) return { ok: false, said: "The server did not start.\n" + service.said() };
      await new Promise((resolve) => setTimeout(resolve, 200));
    }
    const test = started(process.execPath, [join(here, check + ".mjs")], { cwd: here, env });
    const timer = setTimeout(() => test.child.kill(), LIMIT);
    const code = await test.ended;
    clearTimeout(timer);
    return { ok: code === 0, said: test.said(), seconds: Math.round((Date.now() - began) / 1000) };
  } finally {
    service.child.kill();
    await service.ended;
  }
}

let failed = 0;
const queue = [...runs];
await Promise.all(Array.from({ length: Math.min(AT_ONCE, runs.length) }, async () => {
  for (let next = queue.shift(); next; next = queue.shift()) {
    const answer = await run(next), name = next.check + (next.engine ? ` (${next.engine})` : "");
    console.log(answer.ok ? `ok    ${name}, ${answer.seconds} s` : `FAIL  ${name}\n${answer.said}`);
    if (!answer.ok) failed++;
  }
}));
console.log(`${runs.length - failed} of ${runs.length} checks passed`);
process.exit(failed || !runs.length ? 1 : 0);
