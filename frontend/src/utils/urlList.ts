// URL-list parsing helpers.
//
// These mirror the CLI `forgedl download -i` behavior (see
// `read_url_file` / `is_http_url` in src/forgedl/cli.py): one URL per
// line, blank lines and `#` comment lines are skipped, and every other
// line must be a valid HTTP(S) URL. Invalid lines are reported (with
// their 1-based line numbers) instead of being silently dropped.

export interface InvalidUrlLine {
  line: number;
  text: string;
}

export interface UrlListParseResult {
  urls: string[];
  invalid: InvalidUrlLine[];
}

export function isHttpUrl(value: string): boolean {
  try {
    const parsed = new URL(value);
    return (parsed.protocol === "http:" || parsed.protocol === "https:") && parsed.hostname !== "";
  } catch {
    return false;
  }
}

export function parseUrlList(text: string): UrlListParseResult {
  const urls: string[] = [];
  const invalid: InvalidUrlLine[] = [];
  const lines = text.split(/\r?\n/);

  for (let i = 0; i < lines.length; i++) {
    const url = lines[i].trim();
    // Ignore empty lines and comments (mirrors the CLI parser).
    if (!url || url.startsWith("#")) {
      continue;
    }
    if (!isHttpUrl(url)) {
      invalid.push({ line: i + 1, text: url });
      continue;
    }
    urls.push(url);
  }

  return { urls, invalid };
}

// Read a local File as text (FileReader keeps this compatible with
// jsdom-based tests and older browsers).
export function readFileText(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error ?? new Error("Failed to read file"));
    reader.readAsText(file);
  });
}
