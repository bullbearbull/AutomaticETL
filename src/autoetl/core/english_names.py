"""영어로 적은 사람 이름을 회사 이름이나 아이디와 구별한다."""

from __future__ import annotations

import re
from collections.abc import Sequence

# 영어로 적은 이름을 알아보는 말. 회사 이름도 대문자로 시작하는 두세 낱말이라, 흔한 이름이나
# 로마자로 적은 한국 이름이 있어야 사람으로 본다.
_ENGLISH_GIVEN_NAMES = frozenset(
    {
        *("aaron", "adam", "alan", "albert", "alex", "alexander", "alice", "alison", "amanda"),
        *("amy", "andrea", "andrew", "angela", "ann", "anna", "anne", "anthony", "arthur"),
        *("ashley", "barbara", "benjamin", "beth", "betty", "brandon", "brenda", "brian"),
        *("bruce", "carl", "carol", "caroline", "catherine", "charles", "charlotte", "cheryl"),
        *("chloe", "chris", "christian", "christina", "christine", "christopher", "cindy"),
        *("claire", "clara", "craig", "cynthia", "daniel", "david", "deborah", "debra"),
        *("dennis", "diana", "diane", "donald", "donna", "dorothy", "douglas", "dylan"),
        *("edward", "elena", "elizabeth", "ella", "emily", "emma", "eric", "ethan", "eugene"),
        *("eva", "evelyn", "frances", "frank", "gabriel", "gary", "george", "gerald"),
        *("gloria", "grace", "gregory", "hannah", "harold", "harry", "heather", "helen"),
        *("henry", "isabella", "jack", "jacob", "jacqueline", "james", "jane", "janet"),
        *("janice", "jason", "jean", "jeffrey", "jennifer", "jeremy", "jerry", "jessica"),
        *("joan", "joe", "john", "jonathan", "jose", "joseph", "joshua", "joyce", "juan"),
        *("judith", "judy", "julia", "julie", "justin", "karen", "katherine", "kathleen"),
        *("kathryn", "keith", "kelly", "kenneth", "kevin", "kimberly", "kyle", "larry"),
        *("laura", "lauren", "lawrence", "leo", "liam", "linda", "lisa", "logan", "louis"),
        *("lucas", "lucy", "luke", "margaret", "maria", "marie", "marilyn", "mark", "martha"),
        *("martin", "mary", "matthew", "megan", "melissa", "mia", "michael", "michelle"),
        *("mike", "nancy", "natalie", "nathan", "nicholas", "nicole", "noah", "oliver"),
        *("olivia", "oscar", "pamela", "patricia", "patrick", "paul", "paula", "peter"),
        *("philip", "rachel", "ralph", "raymond", "rebecca", "richard", "robert", "roger"),
        *("ronald", "rose", "roy", "russell", "ruth", "ryan", "samantha", "samuel", "sandra"),
        *("sara", "sarah", "scott", "sean", "sharon", "simon", "sofia", "sophia", "sophie"),
        *("stephanie", "stephen", "steve", "steven", "susan", "teresa", "theresa", "thomas"),
        *("timothy", "tom", "tyler", "victoria", "vincent", "virginia", "walter", "wayne"),
        *("william", "zachary"),
    }
)
_ROMANIZED_SURNAMES = frozenset(
    {
        *("ahn", "an", "bae", "baek", "bang", "byun", "cha", "chae", "cho", "choi", "chun"),
        *("chung", "eom", "gang", "gil", "goo", "gu", "gwon", "ha", "ham", "han", "heo"),
        *("hong", "hur", "hwang", "hyun", "im", "jang", "jeon", "jeong", "ji", "jin", "jo"),
        *("joo", "ju", "jun", "jung", "kang", "kil", "kim", "ko", "koo", "ku", "kwak", "kwon"),
        *("lee", "lim", "ma", "maeng", "min", "moon", "myung", "na", "nam", "namgung", "noh"),
        *("oh", "pak", "park", "pyo", "rhee", "ro", "roh", "ryu", "seo", "seok", "seol"),
        *("shim", "shin", "sim", "sin", "so", "son", "song", "suh", "sung", "tak", "uhm"),
        *("um", "wang", "wi", "woo", "yang", "yeo", "yeom", "yi", "yoo", "yoon", "you", "yu"),
        *("yun"),
    }
)
_ROMANIZED_SYLLABLE = (
    "(?:ch|[bdghjkmnprstyw])?(?:yeo|you|yoo|woo|eo|eu|ae|oo|ee|ou|ya|ye|yo|yu|wo|wa|wi|ui|[aeiou])"
    "(?:ng|[nmlkpth])?"
)
_ROMANIZED_GIVEN_NAME_RE = re.compile(f"(?:{_ROMANIZED_SYLLABLE}){{2}}")
_ENGLISH_WORDS_RE = re.compile(r"[A-Za-z][A-Za-z'.-]*(?:,? [A-Za-z][A-Za-z'.-]*){0,3}")
_HONORIFICS = frozenset({"mr", "mrs", "ms", "miss", "dr", "prof"})
_COMPANY_WORDS = frozenset(
    {
        *("agency", "airlines", "associates", "bakery", "bank", "books", "cafe", "center"),
        *("centre", "church", "clinic", "club", "co", "college", "communications", "company"),
        *("construction", "consulting", "corp", "corporation", "design", "electronics"),
        *("energy", "engineering", "enterprise", "enterprises", "entertainment", "fashion"),
        *("financial", "food", "foods", "foundation", "global", "group", "holdings"),
        *("hospital", "hotel", "inc", "industrial", "industries", "institute", "insurance"),
        *("international", "korea", "lab", "labs", "law", "llc", "llp", "logistics", "ltd"),
        *("market", "marketing", "media", "motors", "office", "partners", "pharmacy", "plc"),
        *("products", "restaurant", "school", "services", "shop", "software", "solutions"),
        *("store", "studio", "supply", "systems", "team", "tech", "technologies"),
        *("technology", "telecom", "the", "trade", "trading", "travel", "university"),
        *("ventures", "works"),
    }
)


def _is_english_name(words: Sequence[str]) -> bool:
    """`Alice Brown`, `Kim Minsu`, `Ji-won Park`처럼 영어로 적은 한 사람의 이름인지 본다."""
    if not words or not _COMPANY_WORDS.isdisjoint(words):
        return False
    if words[0] in _ENGLISH_GIVEN_NAMES or words[-1] in _ENGLISH_GIVEN_NAMES:
        return True
    return any(
        surname in _ROMANIZED_SURNAMES
        and _ROMANIZED_GIVEN_NAME_RE.fullmatch("".join(given).replace("-", "")) is not None
        for surname, given in ((words[0], words[1:]), (words[-1], words[:-1]))
    )


def english_name_in(value: str) -> str | None:
    """`Alice Brown`, `Dr. Alice Brown (VIP)`, `Brown, Alice`처럼 사람 이름만 적은 칸을 찾는다."""
    text = " ".join(value.partition("(")[0].split())
    if not text[:1].isupper() or _ENGLISH_WORDS_RE.fullmatch(text) is None:
        return None
    words = [word.strip(".") for word in text.lower().replace(",", "").split()]
    return text if _is_english_name([word for word in words if word not in _HONORIFICS]) else None


__all__ = ["english_name_in"]
