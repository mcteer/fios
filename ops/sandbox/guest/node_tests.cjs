"use strict";

const fs = require("node:fs");
const { run } = require("node:test");
const { spec } = require("node:test/reporters");

const report = Number(process.argv[2]);
const filePath = "/tmp/inputs/test_source.cjs";
const stream = run({files: [filePath], isolation: "process", concurrency: 1});
let emptyFilePass = false;
stream.on("test:pass", ({name, nesting}) => {
    // Node counts an empty file that exits normally as one successful entry.
    if (nesting === 0 && name === filePath) emptyFilePass = true;
});
stream.on("test:summary", ({ counts, file }) => {
    if (file !== undefined) return;
    fs.writeSync(report, JSON.stringify({tests: emptyFilePass && counts.tests === 1 ? 0 : counts.tests, failures: counts.failed}));
    fs.closeSync(report);
    process.exitCode = counts.failed ? 1 : 0;
});
stream.compose(spec).pipe(process.stdout);
