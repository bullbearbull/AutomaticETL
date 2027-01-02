"""공시에 든 XML을 흘려 읽는 공통 부분.

파일 전체를 메모리에 올리지 않고 요소를 만날 때마다 처리기에 넘긴다. DTD가 든 XML은
거절하므로 엔티티를 부풀리는 공격이 통하지 않는다. 스키마나 다른 파일의 주소는
글자로만 다루고 열지 않는다.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple, Protocol
from xml.parsers import expat

from autoetl.xbrl.models import FilingError

#: expat이 이름 공간과 이름 사이에 끼워 주는 글자. 이름 공간 주소에는 빈칸이 올 수 없다.
NAME_SEPARATOR = " "

#: XBRL과 XML의 규격이 정한 이름 공간. 파일에 적힌 글자와 견주기만 하고 접속하지 않는다.
#: https로 바꾸면 공시에 적힌 이름과 달라져 아무 값도 읽지 못한다.
XBRLI = "http://www.xbrl.org/2003/instance"  # NOSONAR(S5332)
LINK = "http://www.xbrl.org/2003/linkbase"  # NOSONAR(S5332)
XLINK = "http://www.w3.org/1999/xlink"
XBRLDI = "http://xbrl.org/2006/xbrldi"  # NOSONAR(S5332)
IX = "http://www.xbrl.org/2013/inlineXBRL"  # NOSONAR(S5332)
XHTML = "http://www.w3.org/1999/xhtml"
XSD = "http://www.w3.org/2001/XMLSchema"
XSI = "http://www.w3.org/2001/XMLSchema-instance"
XML = "http://www.w3.org/XML/1998/namespace"


class QName(NamedTuple):
    """이름 공간까지 붙은 이름."""

    namespace: str
    prefix: str
    local: str


class Namespaces:
    """지금 위치에서 통하는 접두어. `us-gaap:Assets` 같은 값을 풀 때 쓴다."""

    def __init__(self) -> None:
        self._stacks: dict[str, list[str]] = {}
        #: 파일에서 한 번이라도 선언된 이름 공간.
        self.declared: set[str] = set()

    def start(self, prefix: str | None, uri: str | None) -> None:
        self._stacks.setdefault(prefix or "", []).append(uri or "")
        if uri:
            self.declared.add(uri)

    def end(self, prefix: str | None) -> None:
        self._stacks[prefix or ""].pop()

    def resolve(self, qname: str) -> QName:
        """`접두어:이름`을 이름 공간과 함께 돌려준다. 모르는 접두어면 이름 공간이 비어 있다."""
        prefix, _, local = qname.strip().rpartition(":")
        stack = self._stacks.get(prefix)
        return QName(stack[-1] if stack else "", prefix, local)

    def prefix_of(self, namespace: str) -> str:
        """이름 공간에 지금 붙어 있는 접두어. 없으면 빈 글자."""
        for prefix, stack in self._stacks.items():
            if prefix and stack and stack[-1] == namespace:
                return prefix
        return ""


class Handler(Protocol):
    """요소를 만날 때마다 불리는 처리기."""

    namespaces: Namespaces

    def start(self, name: str, attributes: dict[str, str]) -> None: ...

    def end(self, name: str) -> None: ...

    def text(self, data: str) -> None: ...


class StopReading(Exception):
    """더 읽을 필요가 없어 그만 읽는다."""


class MalformedXmlError(FilingError):
    """XML이 깨졌거나 DTD가 들어 있다."""


def read_xml(chunks: Iterable[bytes], handler: Handler, *, name: str) -> None:
    """XML을 흘려 읽어 처리기에 넘긴다. 처리기가 `StopReading`을 던지면 거기서 그친다.

    Raises:
        MalformedXmlError: XML이 깨졌거나 DTD가 들어 있을 때.
    """

    def refuse_doctype(*_: object) -> None:
        raise MalformedXmlError(f"{name}에 DTD가 들어 있어 열지 않습니다.")

    parser = expat.ParserCreate(namespace_separator=NAME_SEPARATOR)
    parser.buffer_text = True
    parser.StartDoctypeDeclHandler = refuse_doctype
    parser.StartNamespaceDeclHandler = handler.namespaces.start
    parser.EndNamespaceDeclHandler = handler.namespaces.end
    parser.StartElementHandler = handler.start
    parser.EndElementHandler = handler.end
    parser.CharacterDataHandler = handler.text
    try:
        for chunk in chunks:
            parser.Parse(chunk, False)
        parser.Parse(b"", True)
    except StopReading:
        return
    except FilingError:
        raise
    except (expat.ExpatError, LookupError, ValueError) as exc:
        # 모르는 인코딩은 LookupError나 ValueError로 온다.
        raise MalformedXmlError(f"{name}은 올바른 XML이 아닙니다.") from exc
