/**
 * Scanned PDFs usually hold each page as one JPEG image (a DCTDecode stream).
 * This finds those streams so the page can be read without a PDF renderer.
 * Other image encodings (Flate, CCITT, JBIG2, JPEG 2000) are not handled.
 */

/** The JPEG images stored as plain DCTDecode streams in `pdf`, in file order. */
export function findJpegImages(pdf) {
  const text = new TextDecoder('latin1').decode(pdf);
  const images = [];
  let at = 0;
  for (;;) {
    const keyword = text.indexOf('stream', at);
    if (keyword === -1) break;
    if (text.startsWith('end', keyword - 3)) {
      at = keyword + 6;
      continue;
    }
    let start = keyword + 6;
    if (text[start] === '\r') start++;
    if (text[start] === '\n') start++;
    const end = text.indexOf('endstream', start);
    if (end === -1) break;
    const dict = text.slice(text.lastIndexOf('obj', keyword) + 3, keyword);
    if (/\/Filter\s*(?:\/DCTDecode\b|\[\s*\/DCTDecode\s*\])/.test(dict)) {
      let stop = end;
      while (stop > start && (pdf[stop - 1] === 0x0a || pdf[stop - 1] === 0x0d)) stop--;
      if (pdf[start] === 0xff && pdf[start + 1] === 0xd8) images.push(pdf.subarray(start, stop));
    }
    at = end + 9;
  }
  return images;
}

/**
 * Size and colour channels of a JPEG, from its first start-of-frame marker,
 * or null when the bytes are not a JPEG.
 */
export function jpegInfo(jpeg) {
  if (jpeg[0] !== 0xff || jpeg[1] !== 0xd8) return null;
  let at = 2;
  while (at + 9 < jpeg.length) {
    if (jpeg[at] !== 0xff) return null;
    const marker = jpeg[at + 1];
    if (marker === 0xd8 || (marker >= 0xd0 && marker <= 0xd7) || marker === 0x01) {
      at += 2;
      continue;
    }
    const length = (jpeg[at + 2] << 8) | jpeg[at + 3];
    const isFrame = marker >= 0xc0 && marker <= 0xcf && marker !== 0xc4 && marker !== 0xc8 && marker !== 0xcc;
    if (isFrame) {
      return {
        height: (jpeg[at + 5] << 8) | jpeg[at + 6],
        width: (jpeg[at + 7] << 8) | jpeg[at + 8],
        components: jpeg[at + 9],
      };
    }
    at += 2 + length;
  }
  return null;
}
