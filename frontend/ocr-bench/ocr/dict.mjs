/**
 * Reads the `PostProcess.character_dict` list out of a PaddleOCR inference.yml.
 * The list is one YAML item per line ("  - 가"); an item that YAML would read
 * as something else is single-quoted, with '' standing for one quote.
 */
export function parseCharacterDict(yml) {
  const lines = yml.split(/\r?\n/);
  const start = lines.findIndex((line) => /^\s*character_dict:\s*$/.test(line));
  if (start === -1) throw new Error('inference.yml has no character_dict');
  const dict = [];
  for (const line of lines.slice(start + 1)) {
    const item = /^(\s*)- (.*)$/.exec(line);
    if (!item) break;
    let value = item[2];
    if (value.length >= 2 && value.startsWith("'") && value.endsWith("'")) {
      value = value.slice(1, -1).replaceAll("''", "'");
    } else if (value.length >= 2 && value.startsWith('"') && value.endsWith('"')) {
      value = JSON.parse(value);
    }
    dict.push(value);
  }
  return dict;
}
