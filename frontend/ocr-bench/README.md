# 브라우저 안 한국어 OCR 시험판 (ocr-bench)

체험판(브라우저 안 데모)에 스캔 문서 글자 읽기를 넣을 수 있는지 측정해 보는 시험 페이지다. PDF(스캔본이든 일반 PDF든)나 그림 파일 한 쪽을 브라우저 안에서만 읽고, 단계별 시간과 정답(또는 PDF 안의 글자 층)과 비교한 글자 오류율(CER)을 보여 준다. 파일은 어디로도 보내지 않는다. 체험판·앱 코드와는 따로 있고, 빌드·CI에 들어가지 않는다.

## 쓰는 것

| 것 | 내용 | 라이선스 |
| -- | -- | -- |
| 글자 위치 찾기 | PaddlePaddle `PP-OCRv5_mobile_det_onnx` (4.8MB) | Apache-2.0 |
| 한국어 글자 읽기 | PaddlePaddle `korean_PP-OCRv5_mobile_rec_onnx` (13.4MB, 글자 11,945개) | Apache-2.0 |
| 실행기 | `onnxruntime-web` 1.31.1: WebGPU용 `ort.min.mjs`(JSEP, 29.5MB), CPU용 `ort.wasm.min.mjs`(14.8MB) | MIT |
| PDF 그리기 | `pdfjs-dist` 6.5.438: `pdf.min.mjs`·`pdf.worker.min.mjs`(1.7MB), 그림 풀기 wasm 3개(JBIG2·JPEG 2000·색 관리, 0.4MB), 한국어 CMap 24개 | Apache-2.0 |

파일은 저장소에 넣지 않고 `fetch_assets.mjs`가 받아 `assets/`에 둔다. 받을 때마다 고정한 SHA-256(실행기는 npm 무결성 값)과 맞춰 보고, 다르면 멈춘다. 모델은 Hugging Face 커밋 해시로 고정했다.

실행기의 새 WebGPU 묶음(`ort.webgpu.min.mjs`)은 쓰지 않는다. 그 안의 런타임이 `new Function`을 써서 체험판의 보안 정책(`'unsafe-eval'` 없음)에 막힌다. JSEP 묶음은 eval 없이 돈다.

pdf.js는 보통 PDF를 별도 일꾼(Web Worker) 파일에서 푼다. 체험판 정책은 `worker-src blob:`만 열어 두어 그 파일을 못 띄우므로, 일꾼 모듈을 먼저 불러 두고 PDF를 메인 스레드에서 푼다(콘솔에 pdf.js의 "fake worker" 경고가 한 줄 나온다). 한 쪽을 그리는 데 0.2초쯤이라 이 시험에선 문제없다.

## 돌리기

```bash
node frontend/ocr-bench/fetch_assets.mjs     # 처음 한 번, 약 64MB
node frontend/ocr-bench/serve.mjs            # http://127.0.0.1:8765/ 를 브라우저로 연다
```

`serve.mjs`는 이 컴퓨터(127.0.0.1)에서만 열리고, 체험판과 같은 Content-Security-Policy를 보낸다. 그래서 여기서 돌면 체험판 안에서도 돈다. `--isolated`를 붙이면 COOP/COEP를 보내 WebAssembly가 여러 스레드를 쓴다(GitHub Pages는 이 헤더를 못 보내서 체험판은 한 스레드다).

페이지에서 글자 찾기 해상도를 고르고 "측정"을 누른다. 실행 방식은 고르지 않는다. WebGPU로 돌리고, 이 브라우저에 WebGPU가 없거나 WebGPU로 돌다 실패하면 저절로 CPU(WebAssembly)로 돌린다. 결과에 실제로 쓴 방식과 CPU로 바꾼 까닭이 나온다. "전체 측정"은 WebGPU·CPU × 960·1600px을 차례로 측정하고, "결과 복사"는 결과를 JSON으로 복사한다. 파일을 고르면 그 파일의 "쪽" 칸에 적은 쪽을 읽는다(쪽 수보다 크면 마지막 쪽). PDF에 글자 층이 있으면(일반 PDF, 글자 층을 넣은 스캔본) 그 글자와 비교해 "글자 층과 다른 비율"을 내고, 글자 층이 없는 스캔본이나 그림 파일은 오류율을 세지 않는다. 글자 층도 기계가 만든 것일 수 있어서 정답이라고 부르지 않는다.

그래픽 칩 없는 컴퓨터에서 측정하기:

```bash
cd frontend
node ocr-bench/run_headless.mjs --backend=cpu --sizes=960,1600 --repeat=3
node ocr-bench/run_headless.mjs --backend=cpu --isolated          # 스레드 4개
node ocr-bench/run_headless.mjs --backend=webgpu --swiftshader    # 소프트웨어 WebGPU: 같은 글자가 나오는지만 본다
node ocr-bench/run_headless.mjs --file=demo-public/samples/support-report.pdf --page=2   # 고른 PDF의 2쪽
```

프록시 뒤에서 `fetch_assets.mjs`가 내려받지 못하면 `NODE_USE_ENV_PROXY=1`을 붙인다(Node 22.21 이상).

## 하는 일

1. 쪽 그림: PDF면 pdf.js로 고른 쪽을 200dpi로 그린다. 스캔 그림이 어떤 방식으로 담겼든, 글자로 된 PDF든 같다(JPEG, 무손실, 흑백 팩스식 CCITT, JPEG 2000은 확인했고, JBIG2도 pdf.js의 wasm으로 풀지만 따로 확인하지는 않았다). 그림 파일은 그대로 쓴다.
2. 글자 위치 찾기: 긴 변을 960px(모델 기본)로 줄이고 32 배수로 맞춰 DB 모델을 돌린 뒤, PaddleOCR `DBPostProcess`와 같은 값(0.3 / 0.6 / unclip 1.5)으로 상자를 만든다. OpenCV·pyclipper 대신 `ocr/geometry.mjs`가 같은 계산을 한다.
3. 줄 읽기: 상자마다 높이 48px로 잘라(세로로 긴 상자는 돌려서) 한국어 모델에 넣고 CTC로 글자를 푼다. CPU는 한 줄씩(빈칸 채우기 없음), WebGPU는 8줄씩 묶는다.
4. 읽는 순서: 위에서 아래 줄, 줄 안에서 왼쪽에서 오른쪽.
5. 점수: 정답(예시 파일) 또는 PDF 글자 층과 비교한 글자 오류율. 기본 값은 띄어쓰기·줄바꿈을 빼고 센다. "띄어쓰기까지 센" 값은 공백도 센다.

## 예시 파일

`sample/scan-p1.pdf`는 체험판 연습 파일 `demo-public/samples/support-report.pdf` 1쪽을 200dpi 회색으로 그린 뒤 0.4도 기울이고, 살짝 흐리게 하고, 잡음과 회색 종이 색을 넣어 JPEG(품질 72)로 담은 그림 PDF다. `sample/scan-p1.txt`는 같은 쪽의 글자 층을 줄 단위로 뽑은 정답이다. 만든 방법은 `make_sample.mjs`(poppler-utils와 ImageMagick 필요). 진짜 스캐너로 뜬 문서보다 깨끗하다.

## 측정값 (2026-12-04, 클라우드 Chromium 158, 그래픽 칩 없음, CPU 4개)

| 방식 | 글자 찾기 | 처음 준비 | 한 쪽 (2회째부터) | 글자 오류율 | 띄어쓰기까지 |
| -- | -- | -- | -- | -- | -- |
| CPU 1스레드 (Pages와 같은 조건) | 960px | 모델 만들기 약 0.8초 | 약 4.4초 | 0.3% (316자 중 1자) | 5.5% |
| CPU 1스레드 | 1600px | 같음 | 약 5.1초 | 0.3% | 6.6% |
| CPU 4스레드 (`--isolated`) | 960px | 같음 | 약 1.8초 | 0.3% | 5.5% |
| WebGPU (소프트웨어, 속도 의미 없음) | 960px | – | – | 0.3% | 5.9% |

예시 파일도 이제 pdf.js로 그린다(1655×2341px, 쪽 그림 준비 약 0.16초). 오류율은 0.3%로 그대로다.

다른 PDF (CPU 1스레드, 960px, 연습 보고서를 바꿔 만든 것):

| 파일 | 쪽 | 쪽 그림 준비 | 읽기 | 글자 층/원본과 다른 비율 |
| -- | -- | -- | -- | -- |
| 일반 PDF (연습 보고서 원본, 글꼴 넣음) | 1쪽 / 2쪽 | 0.18초 | 4.7초 / 3.5초 | 0% / 0% |
| 무손실(Flate) 회색 스캔 PDF | 2쪽 | 0.17초 | 3.7초 | 0% |
| 흑백 팩스식(CCITT G4) 스캔 PDF | 1쪽 | 0.17초 | 4.6초 | 0% |
| JPEG 2000 회색 스캔 PDF | 1쪽 | 0.30초 | 4.7초 | 0% |
| 한국어 글꼴을 넣지 않은 PDF (CMap 사용) | 1쪽 | 0.15초 | 1.0초 | 0% |

스캔 PDF 세 개는 글자 층이 없어서 원본 PDF의 글자 층과 따로 비교했다. 글꼴을 넣지 않은 PDF는 이 컴퓨터에 없는 글꼴 대신 다른 글꼴로 그려지므로, 쓰는 컴퓨터에 따라 결과가 달라질 수 있다.

시간의 대부분은 줄 읽기(30줄, 1스레드 약 3.5~4초)다. 1600px로 찾아도 이 예시에선 상자 수와 오류율이 같고 찾기만 1초쯤 느려졌다. 클라우드 컴퓨터는 다른 일과 CPU를 나눠 써서 같은 설정도 20%쯤 오르내린다.

## 측정값 (2026-12-04, Mac, Apple 그래픽 칩 Metal 3, Chromium 156)

"전체 측정"으로 잰 예시 파일 값. 모델은 이미 받아 둔 상태라 내려받기 시간은 없다.

| 방식 | 글자 찾기 | 첫 회 | 한 쪽 (2회째부터) | 글자 오류율 | 띄어쓰기까지 |
| -- | -- | -- | -- | -- | -- |
| WebGPU (줄 8개씩 읽기) | 960px | 0.67초 | 약 0.61초 | 0.3% (316자 중 1자) | 5.2% |
| WebGPU | 1600px | 0.75초 | 약 0.68초 | 0.3% | 6.2% |
| CPU 1스레드 | 960px | 1.93초 | 약 1.89초 | 0.3% | 5.0% |
| CPU 1스레드 | 1600px | 2.22초 | 약 2.21초 | 0.3% | 5.5% |

- WebGPU가 CPU보다 약 3배 빠르다. 줄 읽기가 CPU 약 1.5초(한 줄씩 30번)에서 WebGPU 약 0.33~0.43초(8줄씩 4번)로, 글자 찾기(960px)가 약 0.19초에서 약 0.07초로 줄었다.
- 줄 자르기는 어느 쪽이든 약 0.1초로, WebGPU에선 시간의 6분의 1쯤 된다.
- 1600px는 이 예시에서 오류율이 같고 느리기만 하다. 960px로 충분하다.
- 틀린 1자는 설정마다 다르다(CPU 960px는 "숫"을 "슷"으로 읽었고, 나머지 셋은 마침표 하나를 빠뜨렸다). 띄어쓰기 차이는 쌍점·마침표 뒤("부서:고객지원팀", "1.개요"), 숫자 사이("2027년1월"), 짧은 낱말 사이("상담경로")를 붙여 쓴 것이다.
- 같은 CPU 1스레드도 이 Mac이 클라우드 컴퓨터보다 약 2.3배 빠르다. 열 쪽짜리 스캔 PDF라면 WebGPU 약 6초, CPU 약 19초가 걸리는 셈이다(줄 수가 비슷할 때).

## 테스트

```bash
node --test frontend/ocr-bench/tests/*.test.mjs
```
