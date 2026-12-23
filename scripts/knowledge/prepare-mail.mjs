#!/usr/bin/env node
// SPDX-License-Identifier: MIT
import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdtemp, mkdir, readFile, rm, writeFile, rename } from "node:fs/promises";
import { promisify } from "node:util";
import { fileURLToPath } from "node:url";
import path from "node:path";

process.umask(0o077);
const exec = promisify(execFile);
const reader = fileURLToPath(new URL("./mailcrawl-read.mjs", import.meta.url));
if (process.argv.length === 3 && process.argv[2] === "--help") {
  process.stdout.write(
    "Usage: node prepare-mail.mjs --scripts DIR --account ALIAS --id THREAD_ID [--id THREAD_ID ...] --output-dir NEW_DIR\n" +
    "Prepare 1 to 10 threads locally using OpenClaw's knowledge-source-ingest/scripts directory.\n" +
    "The private output contains mail. Hand it to the scribe only after success and remove it after use.\n"
  );
  process.exit(0);
}
const opts = { ids: [] };
let scratch;
let output;
let created = false;
let stage = "arguments";
try {
  const args = process.argv.slice(2);
  while (args.length) {
    const flag = args.shift();
    const value = args.shift();
    if (!value || value.startsWith("--")) throw new Error();
    if (flag === "--id") opts.ids.push(value);
    else if (flag === "--scripts" && !opts.scripts) opts.scripts = value;
    else if (flag === "--account" && !opts.account) opts.account = value;
    else if (flag === "--output-dir" && !opts.output) opts.output = value;
    else throw new Error();
  }
  if (!opts.scripts || !opts.account || !opts.output || !opts.ids.length || opts.ids.length > 10) throw new Error();
  stage = "destination";
  output = path.resolve(opts.output);
  await mkdir(output, { mode: 0o700 });
  created = true;
  scratch = await mkdtemp(path.join(path.dirname(output), ".mailcrawl-prepare-"));
  const selected = path.join(scratch, "selected");
  stage = "reader";
  await exec(process.execPath, [reader, "threads", "--strict", "--account", opts.account,
    ...opts.ids.flatMap(id => ["--id", id]), "--output-dir", selected]);
  const batchBytes = await readFile(path.join(selected, "batch.json"));
  const batch = JSON.parse(batchBytes);
  const normalizer = path.join(opts.scripts, "gmail-normalize.mjs");
  const manifest = path.join(opts.scripts, "source-manifest.mjs");
  for (const [index, item] of batch.threads.entries()) {
    stage = "triage";
    const destination = path.join(output, String(index + 1));
    await mkdir(destination, { mode: 0o700 });
    const input = path.join(selected, item.id + ".json");
    const original = JSON.parse(await readFile(input, "utf8"));
    const expected = new Set(original.messages.filter(message => !message.labelIds?.includes("DRAFT")).map(message => message.id));
    const common = ["--account", batch.account, "--input", input];
    const triage = await exec(process.execPath, [normalizer, "triage", ...common, "--output", "-"]);
    const row = JSON.parse(triage.stdout);
    if (row.thread_id !== item.id || row.history_id !== item.historyId || !row.messages_digest || row.error) throw new Error();
    await writeFile(path.join(destination, "triage.json"), JSON.stringify(row), { flag: "wx", mode: 0o600 });
    stage = "messages";
    const messages = path.join(destination, "messages.jsonl");
    await exec(process.execPath, [normalizer, "messages", ...common, "--output", messages]);
    const rows = (await readFile(messages, "utf8")).trim().split("\n").map(line => JSON.parse(line));
    if (!rows.length || rows.length !== expected.size || rows.length !== row.message_count || rows.some(row =>
      row.payload?.account !== batch.account.toLowerCase() || row.payload?.gmail_thread_id !== item.id ||
      !expected.has(row.payload?.message_id) ||
      row.id !== item.id + "/" + row.payload.message_id || !Number.isFinite(Date.parse(row.occurred_at))) ||
      new Set(rows.map(row => row.id)).size !== rows.length) throw new Error();
    const times = rows.map(row => Date.parse(row.occurred_at));
    const start = new Date(Math.min(...times)).toISOString();
    const end = new Date(Math.max(...times) + 1).toISOString();
    const sourceKey = `gmail:${batch.account.toLowerCase()}/${item.id}`;
    stage = "snapshot";
    await exec(process.execPath, [manifest, "snapshot", "--provider", "gmail", "--source-key", sourceKey,
      "--coverage-start", start, "--coverage-end", end, "--completeness", "partial", "--input", messages,
      "--output", path.join(destination, "manifest.jsonl.gz"), "--summary", path.join(destination, "snapshot.json")]);
    const summary = JSON.parse(await readFile(path.join(destination, "snapshot.json"), "utf8"));
    const bytes = await readFile(path.join(destination, "manifest.jsonl.gz"));
    const hash = createHash("sha256").update(bytes).digest("hex");
    if (summary.source?.provider !== "gmail" || summary.source?.key !== sourceKey ||
        summary.item_count !== rows.length || summary.coverage?.completeness !== "partial" ||
        summary.coverage.start !== start || summary.coverage.end !== end ||
        summary.manifest_sha256 !== hash) throw new Error();
  }
  stage = "completion";
  await writeFile(path.join(output, ".batch.tmp"), batchBytes, { flag: "wx", mode: 0o600 });
  await rename(path.join(output, ".batch.tmp"), path.join(output, "batch.json"));
  process.stdout.write(JSON.stringify({ ok: true, threads: batch.threads.length }) + "\n");
} catch {
  if (created) await rm(output, { recursive: true, force: true });
  process.stdout.write(JSON.stringify({ ok: false, error: "mail preparation failed", stage }) + "\n");
  process.exitCode = 2;
} finally {
  if (scratch) await rm(scratch, { recursive: true, force: true });
}
