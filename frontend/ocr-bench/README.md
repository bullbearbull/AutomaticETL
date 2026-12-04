# 브라우저 안 한국어 OCR 시험판 (ocr-bench)

체험판(브라우저 안 데모)에 스캔 문서 글자 읽기를 넣을 수 있는지 재 보는 시험 페이지다. 스캔 PDF 한 쪽을 브라우저 안에서만 읽고, 단계별 시간과 정답과 비교한 글자 오류율(CER)을 보여 준다. 파일은 어디로도 보내지 않는다. 체험판·앱 코드와는 따로 있고, 빌드·CI에 들어가지 않는다.

## 쓰는 것

| 것 | 내용 | 라이선스 |
| -- | -- | -- |
| 글자 위치 찾기 | PaddlePaddle `PP-OCRv5_mobile_det_onnx` (4.8MB) | Apache-2.0 |
| 한국어 글자 읽기 | PaddlePaddle `korean_PP-OCRv5_mobile_rec_onnx` (13.4MB, 글자 11,945개) | Apache-2.0 |
| 실행기 | `onnxruntime-web` 1.31.1: WebGPU용 `ort.min.mjs`(JSEP, 29.5MB), CPU용 `ort.wasm.min.mjs`(14.8MB) | MIT |

파일은 저장소에 넣지 않고 `fetch_assets.mjs`가 받아 `assets/`에 둔다. 받을 때마다 고정한 SHA-256(실행기는 npm 무결성 값)과 맞춰 보고, 다르면 멈춘다. 모델은 Hugging Face 커밋 해시로 고정했다.

실행기의 새 WebGPU 묶음(`ort.webgpu.min.mjs`)은 쓰지 않는다. 그 안의 런타임이 `new Function`을 써서 체험판의 보안 정책(`'unsafe-eval'` 없음)에 막힌다. JSEP 묶음은 eval 없이 돈다.

## 돌리기

```bash
node frontend/ocr-bench/fetch_assets.mjs     # 처음 한 번, 약 62MB
node frontend/ocr-bench/serve.mjs            # http://127.0.0.1:8765/ 를 브라우저로 연다
```

`serve.mjs`는 이 컴퓨터(127.0.0.1)에서만 열리고, 체험판과 같은 Content-Security-Policy를 보낸다. 그래서 여기서 돌면 체험판 안에서도 돈다. `--isolated`를 붙이면 COOP/COEP를 보내 WebAssembly가 여러 스레드를 쓴다(GitHub Pages는 이 헤더를 못 보내서 체험판은 한 스레드다).

페이지에서 실행 방식(WebGPU/CPU)과 글자 찾기 해상도를 고르고 "재기"를 누른다. "모두 재기"는 WebGPU·CPU × 960·1600px을 차례로 재고, "결과 복사"는 결과를 JSON으로 복사한다. 파일을 고르면 그 파일을 읽는다(JPEG로 담긴 스캔 PDF나 그림 파일, 정답이 없어 오류율은 안 셈).

그래픽 칩 없는 컴퓨터에서 재기:

```bash
cd frontend
node ocr-bench/run_headless.mjs --backend=cpu --sizes=960,1600 --repeat=3
node ocr-bench/run_headless.mjs --backend=cpu --isolated          # 스레드 4개
node ocr-bench/run_headless.mjs --backend=webgpu --swiftshader    # 소프트웨어 WebGPU: 같은 글자가 나오는지만 본다
```

프록시 뒤에서 `fetch_assets.mjs`가 내려받지 못하면 `NODE_USE_ENV_PROXY=1`을 붙인다(Node 22.21 이상).

## 하는 일

1. 쪽 그림: PDF면 안의 첫 JPEG(DCTDecode)를 꺼낸다. 다른 방식으로 담긴 그림은 못 읽는다.
2. 글자 위치 찾기: 긴 변을 960px(모델 기본)로 줄이고 32 배수로 맞춰 DB 모델을 돌린 뒤, PaddleOCR `DBPostProcess`와 같은 값(0.3 / 0.6 / unclip 1.5)으로 상자를 만든다. OpenCV·pyclipper 대신 `ocr/geometry.mjs`가 같은 계산을 한다.
3. 줄 읽기: 상자마다 높이 48px로 잘라(세로로 긴 상자는 돌려서) 한국어 모델에 넣고 CTC로 글자를 푼다. CPU는 한 줄씩(빈칸 채우기 없음), WebGPU는 8줄씩 묶는다.
4. 읽는 순서: 위에서 아래 줄, 줄 안에서 왼쪽에서 오른쪽.
5. 점수: 정답과 비교한 글자 오류율. 기본 값은 띄어쓰기·줄바꿈을 빼고 센다. "띄어쓰기까지 센 오류율"은 공백도 센다.

## 예시 파일

`sample/scan-p1.pdf`는 체험판 연습 파일 `demo-public/samples/support-report.pdf` 1쪽을 200dpi 회색으로 그린 뒤 0.4도 기울이고, 살짝 흐리게 하고, 잡음과 회색 종이 색을 넣어 JPEG(품질 72)로 담은 그림 PDF다. `sample/scan-p1.txt`는 같은 쪽의 글자 층을 줄 단위로 뽑은 정답이다. 만든 방법은 `make_sample.mjs`(poppler-utils와 ImageMagick 필요). 진짜 스캐너로 뜬 문서보다 깨끗하다.

## 재 본 값 (2026-12-04, 클라우드 Chromium 158, 그래픽 칩 없음, CPU 4개)

| 방식 | 글자 찾기 | 처음 준비 | 한 쪽 (2회째부터) | 글자 오류율 | 띄어쓰기까지 |
| -- | -- | -- | -- | -- | -- |
| CPU 1스레드 (Pages와 같은 조건) | 960px | 모델 만들기 약 0.8초 | 약 4.4초 | 0.3% (316자 중 1자) | 5.5% |
| CPU 1스레드 | 1600px | 같음 | 약 5.1초 | 0.3% | 6.6% |
| CPU 4스레드 (`--isolated`) | 960px | 같음 | 약 1.8초 | 0.3% | 5.5% |
| WebGPU (소프트웨어, 속도 의미 없음) | 960px | – | – | 0.3% | 5.9% |

시간의 대부분은 줄 읽기(30줄, 1스레드 약 3.5~4초)다. 1600px로 찾아도 이 예시에선 상자 수와 오류율이 같고 찾기만 1초쯤 느려졌다. 클라우드 컴퓨터는 다른 일과 CPU를 나눠 써서 같은 설정도 20%쯤 오르내린다. 진짜 그래픽 칩의 WebGPU 속도는 Mac 같은 실제 기기에서 재야 한다.

## 테스트

```bash
node --test frontend/ocr-bench/tests/*.test.mjs
```
