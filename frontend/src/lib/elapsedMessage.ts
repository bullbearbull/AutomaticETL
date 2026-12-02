/**
 * The "already says how long it took" check for [StatusBar]: a number such as
 * `2` or `1.5`, optional whitespace and `초`. Written as a scan so a long
 * message is read once, with no backtracking over the text.
 */
export function hasSecondsInMessage(text: string): boolean {
  let index = 0;
  while (index < text.length) {
    const start = index;
    index = skipDigits(text, index);
    if (index === start) {
      index += 1;
      continue;
    }
    if (text[index] === '.') {
      const afterDot = skipDigits(text, index + 1);
      if (afterDot > index + 1) index = afterDot;
    }
    while (index < text.length && /\s/.test(text[index] as string)) index += 1;
    if (text[index] === '초') return true;
  }
  return false;
}

function skipDigits(text: string, start: number): number {
  let index = start;
  while (index < text.length) {
    const char = text[index] as string;
    if (char < '0' || char > '9') break;
    index += 1;
  }
  return index;
}
