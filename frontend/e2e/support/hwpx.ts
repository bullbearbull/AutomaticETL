/**
 * Minimal valid KS X 6101 OWPML HWPX builder for E2E cross-tab handoff tests.
 */
import { storeZip } from './zip.ts';

export const HWPX_NAME = 'handoff-sample.hwpx';
export const HWPX_PARAGRAPH = '이 문서는 탭 사이 파일 넘기기 테스트용 한글 문서예요.';

export function hwpxFile(name: string = HWPX_NAME, text: string = HWPX_PARAGRAPH) {
  const containerXml =
    '<?xml version="1.0" encoding="UTF-8"?>' +
    '<ocf:container xmlns:ocf="urn:oasis:names:tc:opendocument:xmlns:container">' +
    '<ocf:rootfiles>' +
    '<ocf:rootfile full-path="Contents/content.hpf" media-type="application/hwpml-package+xml"/>' +
    '</ocf:rootfiles>' +
    '</ocf:container>';

  const contentHpf =
    '<?xml version="1.0" encoding="UTF-8"?>' +
    '<opf:package xmlns:opf="http://www.idpf.org/2007/opf/" version="1.0">' +
    '<opf:metadata><opf:title>탭 이동 예시</opf:title></opf:metadata>' +
    '<opf:manifest>' +
    '<opf:item id="header" href="Contents/header.xml" media-type="application/xml"/>' +
    '<opf:item id="section0" href="Contents/section0.xml" media-type="application/xml"/>' +
    '</opf:manifest>' +
    '<opf:spine><opf:itemref idref="header"/><opf:itemref idref="section0"/></opf:spine>' +
    '</opf:package>';

  const headerXml =
    '<?xml version="1.0" encoding="UTF-8"?>' +
    '<hh:head xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head">' +
    '<hh:refList>' +
    '<hh:fontfaces itemCnt="1">' +
    '<hh:fontface lang="HANGUL" fontCnt="1"><hh:font id="0" face="함초롬바탕" type="TTF"/></hh:fontface>' +
    '</hh:fontfaces>' +
    '<hh:charProperties itemCnt="1"><hh:charPr id="0" height="1000"/></hh:charProperties>' +
    '<hh:paraProperties itemCnt="1"><hh:paraPr id="0"/></hh:paraProperties>' +
    '</hh:refList>' +
    '</hh:head>';

  const section0Xml =
    '<?xml version="1.0" encoding="UTF-8"?>' +
    '<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" ' +
    'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">' +
    `<hp:p paraPrIDRef="0"><hp:run charPrIDRef="0"><hp:t>${text}</hp:t></hp:run></hp:p>` +
    '</hs:sec>';

  return {
    name,
    mimeType: 'application/hwp+zip',
    buffer: storeZip([
      { name: 'mimetype', data: 'application/hwp+zip' },
      { name: 'META-INF/container.xml', data: containerXml },
      { name: 'Contents/content.hpf', data: contentHpf },
      { name: 'Contents/header.xml', data: headerXml },
      { name: 'Contents/section0.xml', data: section0Xml },
    ]),
  };
}
