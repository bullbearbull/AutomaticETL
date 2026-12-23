import { buttonCopy, tableCopy, workspaceCopy } from '../src/copy/common.ts';
import {
  evidenceCopy,
  exportCopy,
  extractErrorCopy,
  rereadCopy,
  resultCopy,
  routingCopy,
  settingsCopy,
  unitCopy,
} from '../src/features/extract/copy.ts';
import { openApp, openWithDocx, pickFile, resultRegion, statusLine } from './support/app.ts';
import { DOCX_NAME, docxText } from './support/docx.ts';
import { expect, test } from './support/fixtures.ts';
import { ORIGIN } from './support/server.ts';
import { storeZip } from './support/zip.ts';

function buildRepeatedHeaderFooterPdf(): Buffer {
  const objs: Buffer[] = [Buffer.from('1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n', 'ascii')];
  const kids: string[] = [];
  const pages: Buffer[] = [];
  const contents: Buffer[] = [];
  for (let i = 0; i < 4; i += 1) {
    const pId = 4 + i * 2;
    const cId = 5 + i * 2;
    kids.push(`${pId} 0 R`);
    pages.push(
      Buffer.from(
        `${pId} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents ${cId} 0 R >>\nendobj\n`,
        'ascii',
      ),
    );
    const stream = Buffer.from(
      `BT\n/F1 10 Tf 72 760 Td (Repeated Header Notice) Tj\n/F1 12 Tf 0 -300 Td (Unique content for page ${i + 1}.) Tj\n/F1 10 Tf 0 -410 Td (Repeated Footer - ${i + 1}) Tj\nET\n`,
      'ascii',
    );
    contents.push(
      Buffer.concat([
        Buffer.from(`${cId} 0 obj\n<< /Length ${stream.length} >>\nstream\n`, 'ascii'),
        stream,
        Buffer.from('endstream\nendobj\n', 'ascii'),
      ]),
    );
  }
  objs.push(
    Buffer.from(`2 0 obj\n<< /Type /Pages /Kids [${kids.join(' ')}] /Count 4 >>\nendobj\n`, 'ascii'),
  );
  objs.push(Buffer.from('3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n', 'ascii'));
  for (let i = 0; i < pages.length; i += 1) {
    objs.push(pages[i]!, contents[i]!);
  }
  const parts: Buffer[] = [Buffer.from('%PDF-1.4\n', 'ascii')];
  const offsets: number[] = [];
  let cursor = parts[0]!.length;
  for (const obj of objs) {
    offsets.push(cursor);
    parts.push(obj);
    cursor += obj.length;
  }
  const xrefOffset = cursor;
  parts.push(Buffer.from(`xref\n0 ${objs.length + 1}\n0000000000 65535 f \n`, 'ascii'));
  for (const off of offsets) {
    parts.push(Buffer.from(`${String(off).padStart(10, '0')} 00000 n \n`, 'ascii'));
  }
  parts.push(
    Buffer.from(
      `trailer\n<< /Size ${objs.length + 1} /Root 1 0 R >>\nstartxref\n${xrefOffset}\n%%EOF\n`,
      'ascii',
    ),
  );
  return Buffer.concat(parts);
}

test('the result views switch, and 마크다운으로 보기 shows the raw markdown', async ({ page }) => {
  await openWithDocx(page);
  const result = resultRegion(page);
  const views = result.getByRole('tablist', { name: resultCopy.viewsLabel });
  const shownPanel = result.getByRole('tabpanel');

  await expect(views.getByRole('tab', { name: resultCopy.body })).toHaveAttribute('aria-selected', 'true');
  await expect(shownPanel).toHaveCount(1);

  await views.getByRole('tab', { name: resultCopy.tables(1) }).click();
  await expect(shownPanel).toHaveAccessibleName(resultCopy.tables(1));
  await expect(shownPanel.getByText(resultCopy.tableMeta(unitCopy.page.where(1), 2, 3))).toBeVisible();
  await expect(shownPanel.getByRole('table')).toHaveCount(1);
  await expect(shownPanel.getByText(docxText.paragraph)).toHaveCount(0);

  await views.getByRole('tab', { name: resultCopy.visuals(0) }).click();
  await expect(shownPanel).toHaveAccessibleName(resultCopy.visuals(0));
  await expect(shownPanel.getByText(resultCopy.noVisuals)).toBeVisible();

  await views.getByRole('tab', { name: resultCopy.chunks }).click();
  await expect(shownPanel).toHaveAccessibleName(resultCopy.chunks);
  await expect(shownPanel.getByRole('listitem').first()).toContainText(docxText.paragraph);

  await views.getByRole('tab', { name: resultCopy.markdown }).click();
  await expect(shownPanel).toHaveAccessibleName(resultCopy.markdown);
  const raw = shownPanel.locator('pre');
  // Markdown syntax shows as text, not rendered: no heading and no table.
  await expect(raw).toContainText(`# ${docxText.heading}`);
  await expect(raw).toContainText(`| ${docxText.table[0].join(' | ')} |`);
  await expect(raw).toContainText('| --- | --- | --- |');
  await expect(shownPanel.getByRole('table')).toHaveCount(0);
  await expect(shownPanel.getByRole('heading')).toHaveCount(0);

  await views.getByRole('tab', { name: resultCopy.body }).click();
  await expect(shownPanel).toHaveAccessibleName(resultCopy.body);
  await expect(shownPanel.getByText(docxText.paragraph)).toBeVisible();
});

test('the evidence column says how the page was read, and 자세히 shows the raw record', async ({ page }) => {
  await openWithDocx(page);
  const evidence = page.getByRole('region', { name: workspaceCopy.evidence, exact: true });
  await expect(evidence.getByRole('heading', { name: evidenceCopy.title })).toBeVisible();

  // The server read page 1 as table_heavy (tableAreaRatio < 0.25) / nativeTable from the DOCX structure.
  const sentence = routingCopy.sentence(
    unitCopy.page.where(1),
    routingCopy.phrase(routingCopy.why.hasTables(unitCopy.page.noun), routingCopy.how.nativeTable[0]),
  );
  await expect(evidence.getByRole('listitem')).toHaveText([sentence]);

  // The raw record stays folded: its technical names are not on screen yet.
  const toggle = evidence.getByRole('button', { name: evidenceCopy.report });
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  const report = evidence.locator('pre');
  await expect(report).toBeHidden();
  expect(await evidence.innerText()).not.toContain('table_heavy');
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await expect(report).toBeVisible();
  await expect(report).toContainText(`\`${DOCX_NAME}\``);
  await expect(report).toContainText('`table_heavy`');
});

test('[엑셀용으로 복사하기] puts TSV and an HTML table on the clipboard', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: ORIGIN });
  await openWithDocx(page);
  const body = resultRegion(page).getByRole('tabpanel', { name: resultCopy.body });

  // The empty result line is already in the accessibility tree, as a live
  // region must be for screen readers to read a new message.
  const status = body.getByRole('figure').filter({ hasText: resultCopy.tableName(1) }).getByRole('status');
  await expect(status).toHaveCount(1);
  await expect(status).toBeEmpty();

  // Start from a known clipboard, so a copy that silently did nothing fails.
  await page.evaluate(() => navigator.clipboard.writeText('-'));
  await body.getByRole('button', { name: buttonCopy.copyForExcel }).click();

  const message = tableCopy.copied(resultCopy.tableName(1));
  await expect(body.getByRole('status').filter({ hasText: message })).toBeVisible();

  const clip = await page.evaluate(async () => {
    const [item] = await navigator.clipboard.read();
    if (!item) return null;
    const read = async (type: string) => (item.types.includes(type) ? (await item.getType(type)).text() : null);
    return { types: [...item.types], plain: await read('text/plain'), html: await read('text/html') };
  });
  expect(clip).not.toBeNull();
  expect(clip?.types).toEqual(expect.arrayContaining(['text/plain', 'text/html']));

  const lines = (clip?.plain ?? '').split(/\r?\n/);
  expect(lines).toEqual(docxText.table.map((row) => row.join('\t')));

  const html = clip?.html ?? '';
  expect(html).toMatch(/<table[\s>]/);
  for (const cell of docxText.table[0]) expect(html).toContain(`<th>${cell}</th>`);
  for (const cell of docxText.table[1]) expect(html).toContain(`<td>${cell}</td>`);

  // A second copy empties the line before the same message comes back, so
  // screen readers read it again. An unchanged line would not be read.
  await status.evaluate((line) => {
    const seen = { emptied: false };
    (window as unknown as { copyLine: typeof seen }).copyLine = seen;
    new MutationObserver((records) => {
      if (records.some((record) => record.removedNodes.length > 0)) seen.emptied = true;
    }).observe(line, { childList: true });
  });
  await body.getByRole('button', { name: buttonCopy.copyForExcel }).click();
  await expect
    .poll(() => page.evaluate(() => (window as unknown as { copyLine: { emptied: boolean } }).copyLine.emptied))
    .toBe(true);
  await expect(status).toContainText(message);
});

test('[본문 복사하기] copies the body, and a second copy is read out again', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: ORIGIN });
  await openWithDocx(page);

  // Start from a known clipboard, so a copy that silently did nothing fails.
  await page.evaluate(() => navigator.clipboard.writeText('-'));
  const copy = page.getByRole('button', { name: exportCopy.copyBody });
  await copy.click();

  const line = statusLine(page, exportCopy.copied);
  await expect(line).toBeVisible();
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied).toContain(docxText.paragraph);
  expect(copied).toContain(docxText.table[0].join('\t'));
  expect(copied).not.toContain('# ');
  expect(copied).not.toContain('| --- |');

  // A second copy empties the line before the same message comes back, so
  // screen readers read it again. An unchanged line would not be read.
  await line.evaluate((element) => {
    const seen = { emptied: false };
    (window as unknown as { bodyLine: typeof seen }).bodyLine = seen;
    new MutationObserver((records) => {
      if (records.some((record) => record.removedNodes.length > 0)) seen.emptied = true;
    }).observe(element, { childList: true });
  });
  await copy.click();
  await expect
    .poll(() => page.evaluate(() => (window as unknown as { bodyLine: { emptied: boolean } }).bodyLine.emptied))
    .toBe(true);
  await expect(line).toContainText(exportCopy.copied);
});

test('the evidence column reports stripped header/footer lines and sample text under 자세히', async ({ page }) => {
  await openApp(page);
  await pickFile(page, {
    name: 'hf_check.pdf',
    mimeType: 'application/pdf',
    buffer: buildRepeatedHeaderFooterPdf(),
  });
  await expect(resultRegion(page).getByRole('heading', { level: 2, name: 'hf_check.pdf' })).toBeVisible({
    timeout: 15_000,
  });

  const evidence = page.getByRole('region', { name: workspaceCopy.evidence, exact: true });
  await expect(evidence).toContainText(/쪽마다 되풀이되는 머리글·바닥글 \d+줄은 본문에서 뺐어요\./);
  await evidence.getByRole('button', { name: evidenceCopy.headerFooterDetails }).click();
  await expect(evidence).toContainText('Repeated Header Notice');
});

function xmlPart(name: string, body: string) {
  return { name, data: `<?xml version="1.0" encoding="UTF-8"?>${body}` };
}

function buildMergedHeaderXlsx(): Buffer {
  const relNs = 'http://schemas.openxmlformats.org/package/2006/relationships';
  const docRelNs = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
  const mainNs = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main';
  const ooxml = 'application/vnd.openxmlformats-officedocument.spreadsheetml';
  const inline = (ref: string, text?: string) =>
    text === undefined
      ? `<c r="${ref}" s="1"/>`
      : `<c r="${ref}" s="1" t="inlineStr"><is><t>${text}</t></is></c>`;
  const sheetRows = [
    [inline('A1', 'Item'), inline('B1', 'Score'), inline('C1')],
    [inline('A2'), inline('B2', 'First Half'), inline('C2', 'Second Half')],
    [inline('A3', 'Alpha'), '<c r="B3" s="1"><v>80</v></c>', '<c r="C3" s="1"><v>90</v></c>'],
  ]
    .map((cells, idx) => `<row r="${idx + 1}">${cells.join('')}</row>`)
    .join('');

  return storeZip([
    xmlPart(
      '[Content_Types].xml',
      '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">' +
        `<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>` +
        '<Default Extension="xml" ContentType="application/xml"/>' +
        `<Override PartName="/xl/workbook.xml" ContentType="${ooxml}.sheet.main+xml"/>` +
        `<Override PartName="/xl/worksheets/sheet1.xml" ContentType="${ooxml}.worksheet+xml"/>` +
        `<Override PartName="/xl/styles.xml" ContentType="${ooxml}.styles+xml"/>` +
        '</Types>',
    ),
    xmlPart(
      '_rels/.rels',
      `<Relationships xmlns="${relNs}"><Relationship Id="rId1" Type="${docRelNs}/officeDocument" Target="xl/workbook.xml"/></Relationships>`,
    ),
    xmlPart(
      'xl/workbook.xml',
      `<workbook xmlns="${mainNs}" xmlns:r="${docRelNs}"><sheets><sheet name="Summary" sheetId="1" r:id="rId1"/></sheets></workbook>`,
    ),
    xmlPart(
      'xl/_rels/workbook.xml.rels',
      `<Relationships xmlns="${relNs}">` +
        `<Relationship Id="rId1" Type="${docRelNs}/worksheet" Target="worksheets/sheet1.xml"/>` +
        `<Relationship Id="rId2" Type="${docRelNs}/styles" Target="styles.xml"/></Relationships>`,
    ),
    xmlPart(
      'xl/styles.xml',
      `<styleSheet xmlns="${mainNs}"><fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>` +
        '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>' +
        '<borders count="2"><border/><border><left style="thin"/><right style="thin"/><top style="thin"/><bottom style="thin"/></border></borders>' +
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>' +
        '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>' +
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"/></cellXfs></styleSheet>',
    ),
    xmlPart(
      'xl/worksheets/sheet1.xml',
      `<worksheet xmlns="${mainNs}"><sheetData>${sheetRows}</sheetData>` +
        '<mergeCells count="2"><mergeCell ref="A1:A2"/><mergeCell ref="B1:C1"/></mergeCells></worksheet>',
    ),
  ]);
}

test('merged multi-row XLSX headers render with rowspan/colspan th cells inside thead', async ({ page }) => {
  await openApp(page);
  await pickFile(page, {
    name: 'merged-headers.xlsx',
    mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    buffer: buildMergedHeaderXlsx(),
  });
  await expect(resultRegion(page).getByRole('heading', { level: 2, name: 'merged-headers.xlsx' })).toBeVisible({
    timeout: 15_000,
  });

  const thead = resultRegion(page).locator('thead').first();
  await expect(thead.locator('tr')).toHaveCount(2);
  await expect(thead.locator('th', { hasText: 'Item' })).toHaveAttribute('rowspan', '2');
  await expect(thead.locator('th', { hasText: 'Score' })).toHaveAttribute('colspan', '2');
  await expect(thead.locator('tr').nth(1).locator('th')).toHaveText(['First Half', 'Second Half']);
});

test('invalid page spec shows immediately while typing, disables [다시 읽기], and keeps the result', async ({
  page,
}) => {
  await openWithDocx(page);

  await page.getByRole('button', { name: settingsCopy.summary }).click();
  const pagesInput = page.getByLabel(settingsCopy.pagesLabel);
  await pagesInput.fill('abc');

  // Error displays right away without blurring, and [다시 읽기] stays disabled.
  await expect(page.getByText(settingsCopy.pagesInvalid('abc'))).toBeVisible();
  await expect(page.getByRole('button', { name: rereadCopy.button, exact: true })).toBeDisabled();
  await expect(resultRegion(page).getByRole('alert')).toHaveCount(0);
  await expect(resultRegion(page).getByText(docxText.paragraph)).toBeVisible();
});

test('a page the file does not have cannot replace a good result with an error', async ({ page, pageLog }) => {
  await openWithDocx(page);
  const parses = () => pageLog.requests.filter((url) => new URL(url).pathname === '/api/parse').length;
  const before = parses();

  await page.getByRole('button', { name: settingsCopy.summary }).click();
  const pagesInput = page.getByLabel(settingsCopy.pagesLabel);
  await pagesInput.fill('9');
  await expect(page.getByText(rereadCopy.pageRange(extractErrorCopy.pageRange.why.page(1)))).toBeVisible();
  const reread = page.getByRole('button', { name: rereadCopy.button, exact: true });
  await expect(reread).toBeDisabled();
  await expect(resultRegion(page).getByText(docxText.paragraph)).toBeVisible();
  expect(parses()).toBe(before);

  // A page the file has can be read again.
  await pagesInput.fill('1');
  await reread.click();
  await expect.poll(parses).toBe(before + 1);
  await expect(resultRegion(page).getByText(docxText.paragraph)).toBeVisible();
});

test('the markdown view shows no page comments', async ({ page }) => {
  await openWithDocx(page);
  await page.getByRole('tab', { name: resultCopy.markdown }).click();
  const panel = resultRegion(page).getByRole('tabpanel', { name: resultCopy.markdown });
  await expect(panel).toContainText(docxText.paragraph);
  await expect(panel).not.toContainText('<!--');
});
