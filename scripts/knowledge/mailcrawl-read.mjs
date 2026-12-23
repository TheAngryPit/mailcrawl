#!/usr/bin/env node
// SPDX-License-Identifier: MIT
import { execFile } from "node:child_process";
import { mkdir, writeFile, rm, rename } from "node:fs/promises";
import path from "node:path";

const USAGE =
  "Usage: node mailcrawl-read.mjs check [--account ALIAS]\n" +
  "       node mailcrawl-read.mjs list --after EPOCH_SECONDS [--sent] [--account ALIAS] --output PATH\n" +
  "       node mailcrawl-read.mjs threads --id THREAD_ID [--id THREAD_ID ...] [--account ALIAS] [--strict] --output-dir DIR\n\n" +
  "Reads a local mailcrawl archive for the Learn from Mail scribe, in place of gmail-read.mjs. It runs only\n" +
  "`mailcrawl threads` and `mailcrawl thread --format gmail`, which open the archive and never reach a mailbox.\n\n" +
  "--strict accepts only owner-export messages and cancels the entire batch on a failed read.\n" +
  "check     Confirms mailcrawl runs and the account has an archive and an address; prints {ok, account}.\n" +
  "list      Lists threads with mail at or after EPOCH_SECONDS, oldest change first, as\n" +
  "          {account, after, threads} with threads as {id, historyId, snippet}. historyId is the thread's\n" +
  "          change number. Every thread is listed; gmail-normalize.mjs triage leaves out bulk, automated\n" +
  "          and owner-only mail. --sent is accepted for gmail-read.mjs compatibility and changes nothing.\n" +
  "threads   Writes <THREAD_ID>.json per thread in the Gmail thread shape gmail-normalize.mjs reads.\n\n" +
  "--account names the mailcrawl alias (default personal). MAILCRAWL is the command to run (default\n" +
  "`mailcrawl`; words split on spaces), MAILCRAWL_HOME the archive and MAILCRAWL_CONFIG the config file.\n" +
  "A failure prints {ok: false, problem, detail} and exits 2. problem is cli-missing, not-initialized,\n" +
  "no-address or mailcrawl-error.\n";

const GMAIL_ID = /^[0-9a-f]{6,32}$/i;
const PAGE = 500;

class ReadError extends Error {
  constructor(problem, detail) {
    super(detail);
    this.problem = problem;
  }
}

const command = (process.env.MAILCRAWL || "mailcrawl").split(" ").filter(Boolean);

const run = (args) =>
  new Promise((resolve, reject) => {
    const config = process.env.MAILCRAWL_CONFIG ? ["--config", process.env.MAILCRAWL_CONFIG] : [];
    execFile(
      command[0],
      [...command.slice(1), ...config, ...args],
      { encoding: "utf8", maxBuffer: 256 * 1024 * 1024, timeout: 10 * 60 * 1000 },
      (error, stdout, stderr) => {
        if (error && error.code === "ENOENT") {
          reject(new ReadError("cli-missing", "mailcrawl is not on PATH (set MAILCRAWL)."));
          return;
        }
        resolve({ code: error ? (typeof error.code === "number" ? error.code : 1) : 0, stdout, stderr });
      },
    );
  });

const firstLine = (text) =>
  String(text ?? "")
    .split("\n")
    .map((line) => line.trim())
    .find(Boolean)
    ?.slice(0, 300) ?? "";

async function listing(account, after) {
  const result = await run(["--json", "threads", "--account", account, "--changed-since", String(after), "--limit", String(PAGE)]);
  let body;
  try {
    body = JSON.parse(result.stdout);
  } catch {
    body = undefined;
  }
  if (body?.ok !== true) {
    const detail = String(body?.detail ?? firstLine(result.stderr) ?? "");
    throw new ReadError(/not initialized/.test(detail) ? "not-initialized" : "mailcrawl-error", detail || "mailcrawl threads failed");
  }
  return body;
}

async function check(account) {
  const body = await listing(account, Number.MAX_SAFE_INTEGER);
  if (typeof body.account !== "string" || !body.account) {
    throw new ReadError("no-address", "the mailcrawl config has no email for account " + account);
  }
  return { ok: true, account: body.account };
}

async function list(account, after, output) {
  const { account: address } = await check(account);
  const threads = [];
  let cursor = 0;
  for (;;) {
    const page = await listing(account, cursor);
    for (const row of page.threads) {
      const id = String(row.thread_key).split("/").pop();
      if (Number(row.last_msg_at) >= after && GMAIL_ID.test(id)) {
        threads.push({ id, historyId: String(row.change), snippet: String(row.subject_norm ?? "") });
      }
    }
    if (page.threads.length < PAGE || page.next === cursor) {
      break;
    }
    cursor = page.next;
  }
  await writeFile(output, JSON.stringify({ account: address, after, queries: ["mailcrawl threads"], threads }, null, 1));
  return { ok: true, threads: threads.length };
}

async function threads(account, ids, dir) {
  await mkdir(dir, { recursive: true });
  let written = 0;
  for (const id of ids) {
    if (!GMAIL_ID.test(id)) {
      throw new ReadError("mailcrawl-error", "not a Gmail thread id: " + id);
    }
    const result = await run(["thread", "--account", account, "--id", id, "--format", "gmail"]);
    if (result.code !== 0 && result.code !== 4) {
      let detail = firstLine(result.stdout) || firstLine(result.stderr);
      try {
        detail = JSON.parse(result.stdout).detail ?? detail;
      } catch {}
      throw new ReadError("mailcrawl-error", "thread " + id + ": " + detail);
    }
    if (result.code === 4) {
      process.stderr.write(firstLine(result.stderr) + "\n");
    }
    await writeFile(path.join(dir, id + ".json"), result.stdout);
    written++;
  }
  return { ok: true, threads: written };
}

async function strictThreads(account, ids, dir) {
  if (ids.length < 1 || ids.length > 10 || ids.some(id => !GMAIL_ID.test(id)) ||
      new Set(ids.map(id => id.toLowerCase())).size !== ids.length) {
    throw new ReadError("mailcrawl-error", "invalid batch selection");
  }
  let created = false;
  try {
    const { account: address } = await check(account);
    await mkdir(dir, { mode: 0o700 });
    created = true;
    const records = [];
    for (const id of ids) {
      const result = await run(["thread", "--account", account, "--id", id, "--format", "gmail-owner-export"]);
      if (result.code !== 0) throw new Error();
      const body = JSON.parse(result.stdout);
      if (body.id !== id || typeof body.historyId !== "string" || !/^[1-9][0-9]*$/.test(body.historyId) ||
          !Array.isArray(body.messages) || !body.messages.length ||
          body.messages.some(message => !message || message.threadId !== id || typeof message.id !== "string" || !message.id.trim()) ||
          new Set(body.messages.map(message => message.id)).size !== body.messages.length) throw new Error();
      await writeFile(path.join(dir, id + ".json"), result.stdout, { mode: 0o600, flag: "wx" });
      records.push({ id, historyId: body.historyId });
    }
    const batch = { account: address, completeness: "partial", threads: records.map(({ id, historyId }) => ({ id, historyId })) };
    await writeFile(path.join(dir, ".batch.tmp"), JSON.stringify(batch), { mode: 0o600, flag: "wx" });
    await rename(path.join(dir, ".batch.tmp"), path.join(dir, "batch.json"));
    return { ok: true, threads: records.length };
  } catch {
    if (created) await rm(dir, { recursive: true, force: true });
    throw new ReadError("mailcrawl-error", "strict batch failed");
  }
}

function parse(argv) {
  const [verb, ...rest] = argv;
  const options = { account: "personal", ids: [], sent: false };
  for (let index = 0; index < rest.length; index++) {
    const flag = rest[index];
    const value = () => {
      const next = rest[++index];
      if (next === undefined) {
        throw new ReadError("usage", flag + " needs a value");
      }
      return next;
    };
    if (flag === "--account") options.account = value();
    else if (flag === "--after") options.after = Number(value());
    else if (flag === "--output") options.output = value();
    else if (flag === "--output-dir") options.outputDir = value();
    else if (flag === "--id") options.ids.push(value());
    else if (flag === "--sent") options.sent = true;
    else if (flag === "--strict") options.strict = true;
    else throw new ReadError("usage", "unknown flag " + flag);
  }
  return { verb, options };
}

try {
  const { verb, options } = parse(process.argv.slice(2));
  let result;
  if (options.strict && verb !== "threads") throw new ReadError("usage", "--strict requires threads");
  if (verb === "check") {
    result = await check(options.account);
  } else if (verb === "list" && Number.isFinite(options.after) && options.output) {
    result = await list(options.account, options.after, options.output);
  } else if (verb === "threads" && options.ids.length && options.outputDir) {
    result = options.strict ? await strictThreads(options.account, options.ids, options.outputDir) : await threads(options.account, options.ids, options.outputDir);
  } else {
    process.stderr.write(USAGE);
    process.exit(2);
  }
  process.stdout.write(JSON.stringify(result) + "\n");
} catch (error) {
  if (error instanceof ReadError && error.problem === "usage") {
    process.stderr.write(error.message + "\n" + USAGE);
    process.exit(2);
  }
  const problem = error instanceof ReadError ? error.problem : "mailcrawl-error";
  process.stdout.write(JSON.stringify({ ok: false, problem, detail: String(error.message) }) + "\n");
  process.exit(2);
}
