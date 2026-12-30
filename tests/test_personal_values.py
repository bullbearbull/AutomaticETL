"""값의 모양만 보고 한국 사람 이름과 주소를 알아보는 규칙(지어낸 값만 사용)."""

import pytest

from autoetl.core.english_names import english_name_in
from autoetl.core.personal_values import (
    address_share,
    continues_names,
    is_korean_address,
    is_part_of_address,
    korean_name_in,
    name_share,
)

_PEOPLE = ("홍길동", "김가온", "이나래", "박보람", "최서연", "정지훈")
_COMPANIES = ("한빛상사", "가람물산", "누리전자", "다온식품", "(주)하늘소프트", "이마트", "롯데")


@pytest.mark.parametrize(
    ("cell", "name"),
    [
        ("홍길동", "홍길동"),
        ("  홍길동 ", "홍길동"),
        ("홍 길동", "홍길동"),
        ("홍 길 동", "홍길동"),
        ("홍길동님", "홍길동님"),
        ("홍길동 씨", "홍길동"),
        ("홍길동 과장", "홍길동"),
        ("홍길동 과장님", "홍길동"),
        ("홍길동(휴직)", "홍길동"),
        ("영업1팀 홍길동", "홍길동"),
        ("영업1팀 홍길동 대리", "홍길동"),
        ("홍길동 외 2명", "홍길동"),
        ("홍길동외 2명", "홍길동외"),
        ("홍길동, 김가온", "홍길동"),
        ("홍길동/김가온", "홍길동"),
        ("홍길동,", "홍길동"),
        (", 홍길동,, 김가온", "홍길동"),
        ("홍길동 김가온 이나래", "홍길동"),
        ("박요한", "박요한"),
        ("최백필", "최백필"),
        ("선우진", "선우진"),
        ("선우길동", "선우길동"),
        ("홍과장", "홍과장"),
        ("홍 과장님", "홍과장님"),
        ("홍길동과장", "홍길동과장"),
        ("홍길동선생님", "홍길동선생님"),
        ("영업1팀 홍길동팀장", "홍길동팀장"),
        ("선우길동대표", "선우길동대표"),
        ("구매팀장", None),
        ("서울지점장", None),
        ("운전기사", None),
        ("이용자 안내", None),
        ("신규 이용자", None),
        ("이용자, 한빛상사", None),
        ("이마트", None),
        ("이야기", None),
        ("박물관", None),
        ("정규직", None),
        ("한빛상사", None),
        ("영업1팀", None),
        ("서울시", None),
        ("홍길", None),
        ("Hanbit Trading", None),
        ("A-1001", None),
        ("(주)한빛", None),
        ("", None),
        (" , ", None),
    ],
)
def test_a_cell_that_only_names_people_gives_the_first_name(cell: str, name: str | None) -> None:
    assert korean_name_in(cell) == name


@pytest.mark.parametrize(
    "cell",
    [
        "서울시 강남구 가상로 1, 101호",
        "서울특별시 강남구 가상로 1",
        "(00000) 서울특별시 강남구 가상로 12 (가상동)",
        "서울 가상로 12",
        "경북 가상군 예시읍 예시리 산1-2",
        "경기도 가상시 예시구 예시로12번길 3",
        "부산 예시구 예시로12",
        "부산광역시 예시구 예시동 123-4",
        "서울 예시구 예시1가 24",
        "예시시 예시동 660번지",
        "서울시 강남구 가상로 3길 12",
        "서울시 강남구 가상대로 45길 10-2, 101호",
        "경기도 가상시 예시로 12번길 3",
        "서울 예시구 가상로 3가길 5",
        "서울 예시구 가상로 3길",
        "서울 예시구 가상로 3길12-1",
        "경북 가상군 예시읍 예시리 산 1-2",
        "서울 예시구 가상대로 지하 12",
    ],
)
def test_an_address_has_a_region_and_a_street_number(cell: str) -> None:
    assert is_korean_address(cell)
    assert is_part_of_address(cell)


@pytest.mark.parametrize(
    "cell", ["가상로 12", "예시동 123-4", "가상아파트 101동 1203호", "가상빌딩 3층"]
)
def test_an_address_without_a_region_is_only_part_of_an_address(cell: str) -> None:
    assert not is_korean_address(cell)
    assert is_part_of_address(cell)


@pytest.mark.parametrize(
    "cell",
    [
        "",
        "서울",
        "서울시 강남구",
        "부산시 예시구 지점",
        "서울시 강남구 담당 홍길동",
        "문의로 2번 전화함",
        "다음 달로 3건 넘김",
        "서울 예시구 별도로 3번 안내함",
        "서울 예시구 예시동 3길 공사",
        "서울 예시구 예시로 산 나무 12",
        "서울 예시구 예시로 지하 창고",
        "서울 예시구 예시로 옆 12",
        "매출이 다시 12% 늘었고 예시동으로 이사함",
        "집",
        "본사",
        "2호점",
        "A동",
    ],
)
def test_a_region_or_a_sentence_is_not_an_address(cell: str) -> None:
    assert not is_korean_address(cell)
    assert not is_part_of_address(cell)


def test_a_column_of_names_is_found_under_any_title() -> None:
    assert name_share(_PEOPLE, about_people=False) == 1.0
    assert name_share(["홍길동 과장", "김가온 대리", "이나래 사원"], about_people=False) == 1.0


def test_one_or_two_words_like_names_count_only_when_the_title_is_about_people() -> None:
    assert name_share(["홍길동"], about_people=True) == 1.0
    assert name_share(["홍길동", "김가온"], about_people=True) == 1.0
    assert name_share(["소나무", "이용자"], about_people=False) == 0.0


def test_repeated_and_unfilled_cells_do_not_change_the_share() -> None:
    cells = ["홍길동", "홍길동 ", "홍길동", "미정", "없음", "해당 없음", "-", "N/A", " "]

    assert name_share(cells, about_people=True) == 1.0
    assert name_share(["-", "", "없음"], about_people=True) == 0.0

    company = ["한빛상사", " 한빛상사", "한빛상사 ", "한빛상사\t", "한빛상사  "]
    assert name_share([*_PEOPLE[:3], *company], about_people=False) == 0.75


def test_people_mixed_with_companies_count_when_the_title_is_about_people() -> None:
    mixed = [*_PEOPLE, *_COMPANIES]

    assert name_share(mixed, about_people=True) == pytest.approx(len(_PEOPLE) / len(mixed))
    assert name_share(_COMPANIES, about_people=True) == 0.0
    # 회사 이름과 섞인 보통 낱말
    assert name_share([*_COMPANIES[:3], "소나무", "이용자", "고구마"], about_people=False) == 0.0


def test_names_next_to_a_company_count_when_the_title_is_about_people() -> None:
    cells = [f"{company} {name}" for company, name in zip(_COMPANIES, _PEOPLE, strict=False)]

    assert name_share(cells, about_people=True) == 1.0
    assert name_share(["영업1팀(홍길동)", "구매팀(김가온)"], about_people=True) == 1.0
    phrases = ["신규 이용자", "가로수 소나무", "햇 고구마", "지방 공무원"]
    assert name_share(phrases, about_people=False) == 0.0


def test_sentences_are_not_names_even_when_the_title_is_about_people() -> None:
    sentences = [
        "이용자 안내 문구를 새로 고쳐서 다음 주에 함께 올리기로 함",
        "오래된 소나무 두 그루를 옮겨 심고 울타리를 새로 침",
        "올해 고구마 수확이 지난해보다 늘어 가격이 조금 내려감",
    ]

    assert name_share(sentences, about_people=True) == 0.0
    assert name_share([" ".join(line.split()[:3]) for line in sentences], about_people=True) == 1.0


@pytest.mark.parametrize(
    "words",
    [
        # 이름과 모양이 같은 낱말이 섞여 있거나 끝 글자가 한쪽으로 몰린 목록
        "이용자 소유자 구매자 배우자 지도자 노동자",
        "이용자 소유자 구매자 공무원 연구원 구성원 임차인",
        "역삼동 서초동 방배동 성수동 신사동 양재동 연희동 정자동",
        "송정동 신정동 정자동 송정리 신창리 연화리 하도리",
        "강남로 강변로 신정로 신정길 송정길 연화길",
        "강남구 서초구 송파구 성동구 노원구 도봉구 양천구 구로구",
        "고구마 양배추 오이지 감자 옥수수 복숭아 바나나 오렌지 자두 토마토 미나리",
        "소나무 전나무 은행나무 감나무 밤나무 배나무 단풍나무 대나무",
        "고양이 강아지 호랑이 원숭이 코끼리 다람쥐 고슴도치 송아지 망아지",
        "구기자 오미자 감초 당귀 천궁 황기 인삼 홍삼 하수오 산수유 결명자",
        "경기도 강원도 제주도 전라도 경상도 충청도",
        "변호사 회계사 간호사 연구원 공무원 자영업 요리사 경비원 강사",
        "정규직 계약직 임시직 일용직 파견직",
        "영업팀 인사팀 구매팀 총무팀 기획팀 연구소 생산부",
        "아버지 어머니 배우자 큰아들 작은딸 할아버지 이모부",
        "오리온 이마트 신세계 다이소 농심 롯데 홈플러스",
        "신청서 주문서 계약서 문의서 인수증",
        "안전성 공정성 유연성 안정성 우수성",
    ],
)
def test_lists_of_ordinary_words_are_not_names(words: str) -> None:
    assert name_share(words.split(), about_people=False) == 0.0


def test_names_with_a_rank_attached_are_found_under_any_title() -> None:
    assert name_share([f"{name}과장" for name in _PEOPLE], about_people=False) == 1.0
    assert name_share([f"{name}님" for name in _PEOPLE], about_people=False) == 1.0


def test_a_few_names_may_share_a_last_letter() -> None:
    same_ending = ["김하준", "이민준", "박예준", "최서연", "정지우"]

    assert name_share(same_ending, about_people=False) == 1.0
    assert name_share(same_ending[:3], about_people=False) == 1.0


@pytest.mark.parametrize(
    "cell",
    [
        "Alice Brown",
        "ALICE BROWN",
        "Brown, Alice",
        "Dr. Alice Brown",
        "Alice B. Brown (VIP)",
        "Kim Minsu",
        "Ji-won Park",
        "Seo Yeon Kim",
        "Alice",
    ],
)
def test_an_english_name_is_found(cell: str) -> None:
    assert english_name_in(cell) is not None


@pytest.mark.parametrize(
    "cell",
    [
        "",
        "Hanbit Trading",
        "Kim Trading",
        "Alice Foods",
        "Blue Ocean",
        "Super Admin",
        "Guest",
        "alice",
        "A-1001",
        "Alice Brown sent the form back to us",
        "alice@example.com",
        "Mr.",
        "홍길동",
    ],
)
def test_a_company_or_an_id_is_not_an_english_name(cell: str) -> None:
    assert english_name_in(cell) is None


def test_an_english_word_alone_is_a_name_only_when_the_title_is_about_people() -> None:
    names = ["Alice Brown", "Peter Stone", "Kim Minsu", "Hanbit Trading"]

    assert name_share(names, about_people=True) == 0.75
    assert name_share(["Alice", "Peter", "Maria"], about_people=True) == 1.0
    assert name_share(["Alice", "Peter", "Maria"], about_people=False) == 0.0
    assert name_share(["Hanbit Trading", "Blue Ocean", "Acme"], about_people=True) == 0.0


@pytest.mark.parametrize(
    "values",
    [
        ["Rose Gold", "Rose Pink", "Rose Red"],
        ["Virginia Beach", "Victoria Falls", "San Jose"],
        ["Martin Red", "Martin Blue", "Martin Green"],
    ],
    ids=["colors", "places", "one-brand"],
)
def test_words_that_are_also_names_are_not_people_under_other_titles(values: list[str]) -> None:
    assert name_share(values, about_people=False) == 0.0


def test_an_honorific_shows_that_a_word_is_a_person() -> None:
    assert name_share(["김지원님", "이정원씨", "박시원님"], about_people=False) == 1.0
    assert name_share(["김지원과장", "이정원대리", "박시원님"], about_people=False) == 1.0
    assert name_share(["방배동지점장", "신천동지점장", "연희동지점장"], about_people=False) == 0.0


@pytest.mark.parametrize("first", ["홍길동", "홍길동 과장", "이주원과장", "Alice Brown"])
def test_the_first_cell_is_one_of_the_names_below(first: str) -> None:
    assert continues_names(first, _PEOPLE)
    assert not continues_names(first, _COMPANIES)


@pytest.mark.parametrize(
    "title",
    [
        *("성명", "신청자", "위원명", "주치의", "담당", "Customer Name", ""),
        *("지점장", "위원장", "조교수", "강사진", "조사관"),
    ],
)
def test_a_title_is_not_one_of_the_names_below(title: str) -> None:
    assert not continues_names(title, _PEOPLE)


def test_the_share_of_addresses_depends_on_what_the_title_says() -> None:
    full = [f"서울시 강남구 가상로 {number}" for number in range(1, 6)]
    parts = [f"가상아파트 101동 {number}호" for number in range(101, 106)]
    floors = ["로비 1층", "옥상 5층", "창고 3호"]

    assert address_share(full, about_places=False) == 1.0
    assert address_share([*full, "본사", "공장"], about_places=False) == pytest.approx(5 / 7)
    assert address_share([full[0], "서울", "부산", "본사"], about_places=False) == 0.0
    assert address_share(parts, about_places=True) == 1.0
    assert address_share(floors, about_places=True) == 1.0
    assert address_share(floors, about_places=False) == 0.0
    assert address_share(["집", "회사", "서울"], about_places=True) == 0.0
    assert address_share([], about_places=True) == 0.0
