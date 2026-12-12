/**
 * Reads a pasted .env file into variables for ShipZen's env import.
 *
 * Handles what such files usually hold: `KEY=value` lines, blank lines and
 * `#` comments, an `export ` prefix, single or double quotes around a value
 * (double quotes understand \n, \t, \" and \\), and ` # comment` after an
 * unquoted value. A double-quoted value may run over several lines. Names are
 * checked with the API's rule, so a bad line is reported before anything is
 * sent. A later line for the same key wins, as in most .env loaders.
 */

export const ENV_KEY_RE = /^[A-Z_][A-Z0-9_]{0,254}$/;

export interface ParsedEnv {
  vars: Record<string, string>;
  /** Lines that couldn't be read, with their 1-based line numbers. */
  problems: { line: number; text: string; reason: string }[];
}

const ESCAPES: Record<string, string> = { n: "\n", r: "\r", t: "\t", '"': '"', "\\": "\\" };

export function parseDotenv(text: string): ParsedEnv {
  const vars: Record<string, string> = {};
  const problems: ParsedEnv["problems"] = [];
  const lines = text.replace(/\r\n?/g, "\n").split("\n");

  for (let i = 0; i < lines.length; i++) {
    const lineNo = i + 1;
    const raw = lines[i];
    const line = raw.trim();
    if (!line || line.startsWith("#")) continue;

    const body = line.replace(/^export\s+/, "");
    const eq = body.indexOf("=");
    if (eq <= 0) {
      problems.push({ line: lineNo, text: raw, reason: "no KEY=value here" });
      continue;
    }
    const key = body.slice(0, eq).trim();
    let rest = body.slice(eq + 1).trimStart();
    let value: string;

    if (rest.startsWith('"')) {
      // Double quotes: escapes, and the value may continue on later lines.
      let out = "";
      let j = 1;
      let closed = false;
      for (;;) {
        while (j < rest.length) {
          const ch = rest[j];
          if (ch === "\\" && j + 1 < rest.length) {
            const next = rest[j + 1];
            out += ESCAPES[next] ?? "\\" + next;
            j += 2;
          } else if (ch === '"') {
            closed = true;
            break;
          } else {
            out += ch;
            j++;
          }
        }
        if (closed || i + 1 >= lines.length) break;
        out += "\n";
        i++;
        rest = lines[i];
        j = 0;
      }
      if (!closed) {
        problems.push({ line: lineNo, text: raw, reason: "the closing quote is missing" });
        continue;
      }
      value = out;
    } else if (rest.startsWith("'")) {
      const end = rest.indexOf("'", 1);
      if (end < 0) {
        problems.push({ line: lineNo, text: raw, reason: "the closing quote is missing" });
        continue;
      }
      value = rest.slice(1, end);
    } else {
      // Unquoted: a " #" starts a comment.
      const hash = rest.search(/\s#/);
      value = (hash >= 0 ? rest.slice(0, hash) : rest).trim();
    }

    if (!ENV_KEY_RE.test(key)) {
      problems.push({
        line: lineNo, text: raw,
        reason: `${key} isn't a valid name (uppercase letters, digits and underscores, not starting with a digit)`,
      });
      continue;
    }
    vars[key] = value;
  }
  return { vars, problems };
}
