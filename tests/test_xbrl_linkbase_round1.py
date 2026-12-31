"""계정 이름 읽기(linkbase)에서 찾은 버그의 회귀 테스트."""

from __future__ import annotations

from autoetl.xbrl.linkbase import Names, NamesHandler
from autoetl.xbrl.xml_stream import read_xml


def test_label_inherits_xml_lang_from_linkbase() -> None:
    xml = """\
<?xml version="1.0" encoding="utf-8"?>
<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase"
               xmlns:xlink="http://www.w3.org/1999/xlink"
               xml:lang="ko">
  <link:labelLink xlink:type="extended" xlink:role="http://www.xbrl.org/2003/role/link">
    <link:loc xlink:type="locator" xlink:href="demo.xsd#demo_Sales" xlink:label="sales"/>
    <link:label xlink:type="resource" xlink:label="sales_ko"
                xlink:role="http://www.xbrl.org/2003/role/label">매출액</link:label>
    <link:label xlink:type="resource" xlink:label="sales_en" xml:lang="en"
                xlink:role="http://www.xbrl.org/2003/role/terseLabel">Sales</link:label>
    <link:labelArc xlink:type="arc" xlink:from="sales" xlink:to="sales_ko"/>
    <link:labelArc xlink:type="arc" xlink:from="sales" xlink:to="sales_en"/>
  </link:labelLink>
</link:linkbase>
""".encode()
    names = Names(languages=("ko", "en"))
    read_xml([xml], NamesHandler(names), name="demo_lab.xml")
    assert names.label_of("demo_Sales") == "매출액"


def test_label_inherits_xml_lang_from_label_link() -> None:
    xml = """\
<?xml version="1.0" encoding="utf-8"?>
<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase"
               xmlns:xlink="http://www.w3.org/1999/xlink">
  <link:labelLink xlink:type="extended" xlink:role="http://www.xbrl.org/2003/role/link"
                  xml:lang="ko">
    <link:loc xlink:type="locator" xlink:href="demo.xsd#demo_Assets" xlink:label="assets"/>
    <link:label xlink:type="resource" xlink:label="assets_ko"
                xlink:role="http://www.xbrl.org/2003/role/label">자산총계</link:label>
    <link:label xlink:type="resource" xlink:label="assets_en" xml:lang="en"
                xlink:role="http://www.xbrl.org/2003/role/label">Total assets</link:label>
    <link:labelArc xlink:type="arc" xlink:from="assets" xlink:to="assets_ko"/>
    <link:labelArc xlink:type="arc" xlink:from="assets" xlink:to="assets_en"/>
  </link:labelLink>
</link:linkbase>
""".encode()
    names = Names(languages=("ko", "en"))
    read_xml([xml], NamesHandler(names), name="demo_lab.xml")
    assert names.label_of("demo_Assets") == "자산총계"
