# 보안 정책

## 취약점 신고

보안 문제는 공개 이슈에 올리지 말고 GitHub의 비공개 취약점 신고를 사용해달라:

<https://github.com/bullbearbull/AutomaticETL/security/advisories>

비공개 신고가 꺼져 있으면 저장소 소유자에게 연락 가능한 경로로 알린다. 신고에는 문제 설명,
재현 단계, 영향 범위, 가능하면 개념 증명을 담아달라.

이 도구는 로컬 파일과 로컬 데이터베이스, 설정한 LLM 엔드포인트를 다룬다. 키 저장, 외부 전송
정책(Secure Mode), 경로 조작, 로그에 남는 민감 정보가 특히 중요한 영역이다.

## 지원 범위

- `main` 브랜치의 최신 커밋
- 공개 릴리스가 나오면 최신 마이너 버전

## 대응 약속

- 신고 확인: 받으면 최선을 다해 7일 이내
- 평가와 수정 일정: 심각도에 따라 신고자와 협의
- 공개: 수정 배포 후 이슈·릴리스 노트로 안내(신고자 동의 아래 크레딧)

## 개발용 오류 보고(기본 꺼짐)

이 도구는 기본으로 오류 정보를 밖으로 보내지 않는다. 개발자가 자기 PC나 시험 환경에서 난
오류를 Sentry로 모아 보고 싶을 때만 켠다.

- 켜는 법: `sentry-sdk`를 설치하고(`pip install 'autoetl[error-reporting]'`, 저장소에서는
  `uv sync`) 환경 변수 `AUTOETL_SENTRY_DSN`에 Sentry 프로젝트 DSN을 넣는다. 이 값이 없으면
  `sentry_sdk`를 불러오지 않고 네트워크도 쓰지 않는다. Sentry가 원래 읽는 `SENTRY_DSN`만으로는
  켜지지 않는다. DSN은 저장소나 코드에 넣지 않는다.
- 실행 환경 이름은 `AUTOETL_SENTRY_ENVIRONMENT`(기본 `development`)로 바꿀 수 있다.
- 보내는 때: CLI와 로컬 웹 UI가 "내부 오류"로 상세 원문을 숨기는 경우와 처리되지 않은 예외.
- 보내는 것: 예외 종류, 스택(모듈·파일 이름·함수·줄 번호와 autoetl 코드 줄), autoetl·Python
  버전, 실행 환경 이름, 보고 위치(`cli.analyze`, `ui` 같은 고정 이름).
- 보내지 않는 것: 예외 메시지(경로·값이 들어갈 수 있어 `[redacted]`로 바꾼다), 지역 변수,
  절대 경로, 호스트 이름, 사용자·요청·쿠키·breadcrumb·명령 인자, autoetl 밖 코드의 원문 줄.
- Sentry 프로젝트 설정에서도 Data Scrubber와 IP 주소 저장 막기를 켜 두기를 권한다.
