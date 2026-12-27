import { readdirSync, readFileSync } from "node:fs";
import { extname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const EM_DASH = "\u2014";
const TARGET_EXTENSIONS = new Set([".ts", ".tsx", ".css"]);

function collectSourceFiles(dir: string): string[] {
  const results: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const fullPath = join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...collectSourceFiles(fullPath));
    } else if (entry.isFile() && TARGET_EXTENSIONS.has(extname(entry.name))) {
      results.push(fullPath);
    }
  }
  return results;
}

describe("Anti-slop UI hygiene guard", () => {
  it("contains zero em dash (U+2014) characters across all frontend/src .ts, .tsx, and .css files", () => {
    const currentDir = resolve(fileURLToPath(new URL(".", import.meta.url)));
    const srcRoot = resolve(currentDir, "..");
    const files = collectSourceFiles(srcRoot);

    expect(files.length).toBeGreaterThan(0);

    const violations: string[] = [];
    for (const filePath of files) {
      const content = readFileSync(filePath, "utf8");
      if (!content.includes(EM_DASH)) continue;

      const relPath = relative(srcRoot, filePath);
      const lines = content.split(/\r?\n/);
      for (let i = 0; i < lines.length; i += 1) {
        if (lines[i].includes(EM_DASH)) {
          violations.push(`${relPath}:${i + 1}: ${lines[i].trim()}`);
        }
      }
    }

    expect(violations).toEqual([]);
  });
});
