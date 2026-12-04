# 실행용 Docker 이미지

## 목적

다이어그램 렌더링에 필요한 외부 도구(mermaid-cli, Chromium, Java, PlantUML, Graphviz)를
호스트에 설치하지 않고, 한 이미지 안에서 실행한다.

## 구성

| 파일 | 역할 |
|------|------|
| `Dockerfile` | `alpine:3.22` 기반 이미지 |
| `docker/mmdc` | mermaid-cli 실행 스크립트. `-p /etc/puppeteer.json` 을 항상 넘긴다 |
| `docker/puppeteer.json` | 시스템 Chromium 경로와 `--no-sandbox` 설정 |
| `docker/plantuml` | `java -jar plantuml.jar` 실행 스크립트 |
| `.dockerignore` | 빌드 컨텍스트를 `pyproject.toml`, `uv.lock`, `docker/`, `src/`(`__pycache__` 제외, 내장 템플릿 포함) 로 제한 |
| `compose.yaml` | `web` 단계를 빌드해 8000 번 포트로 실행 |
| `md2hwpx.sh` | 저장소 코드를 마운트해 `dev` 이미지로 변환하는 실행 스크립트 ([실행 스크립트](#실행-스크립트-md2hwpxsh)) |
| `md2hwpx-standalone.sh` | 복사해 혼자 쓰는, `web` 이미지의 코드로 변환하는 실행 스크립트 ([단독 실행 스크립트](#단독-실행-스크립트-md2hwpx-standalonesh)) |
| `build-images.sh` | `dev`·`web` 이미지를 빌드해 `latest` 와 날짜 태그로 남긴다 ([빌드 스크립트](#빌드-스크립트-build-imagessh)) |

### Dockerfile 단계

Dockerfile 은 네 단계다.

| 단계 | 내용 | 빌드 |
|------|------|------|
| `jre` | PlantUML 에 필요한 모듈만 담은 Java 런타임(`/opt/jre`)을 만든다. `tools` 가 이것만 복사한다 | (빌드용) |
| `tools` | [이미지 내용](#이미지-내용) 의 도구와 Python 의존성 | (다른 단계의 바탕) |
| `web` | `tools` + `git`, 코드(`/app/src`, 내장 템플릿 포함), 빌드한 날짜(`static/build-date`, 페이지 제목 옆에 보인다). `nobody` 로 uvicorn 실행 ([web-service.md](web-service.md)) | `docker build --target web -t md2hwpx-web .` 또는 `docker compose build` |
| `dev` (기본) | `tools` 그대로. 코드는 실행 시 `/work` 에 마운트한다 | `docker build -t md2hwpx .` |

[실행 환경 변수](#실행-환경-변수), "사용법", "실행 스크립트" 는 `dev` 이미지 이야기다.
`web` 이미지는 `PYTHONPATH=/app/src`, `PLANTUML_SECURITY_PROFILE=SANDBOX` 로 바꾼다.

## 이미지 내용

| 항목 | 버전 / 출처 | 비고 |
|------|------|------|
| Python | Alpine `python3` (3.12) | |
| mermaid-cli | npm `@mermaid-js/mermaid-cli` 11.4.2 | `PUPPETEER_SKIP_DOWNLOAD=1`, Alpine `chromium` 사용. npm 은 설치하는 단계에서만 쓰고 지운다 |
| Chromium | Alpine `chromium` | 함께 설치되는 Mesa GPU 드라이버와 LLVM(약 245MB)은 지운다. `--disable-gpu` 로 실행해 쓰지 않는다 |
| PlantUML | GitHub 릴리스 jar 1.2026.9 | `/opt/plantuml/plantuml.jar` |
| Java | Alpine `openjdk17-jdk` 의 `jlink` 로 만든 런타임 → `/opt/jre` | `jre` 단계에서 PlantUML 이 쓰는 모듈(`jdeps --print-module-deps` 결과)만 담는다. 그림·글꼴 라이브러리(`freetype`, `lcms2`, `libjpeg-turbo`, `giflib`, `libpng`)는 `tools` 단계에 설치한다. 없으면 PlantUML 이 실패한다 |
| Graphviz | Alpine `graphviz` | PlantUML 의 시퀀스 외 다이어그램에 필요 |
| 한글 폰트 | Alpine `font-noto-cjk` | 다이어그램 안의 한글 표시 |
| rsvg-convert | Alpine `rsvg-convert` | SVG 이미지를 PNG 로 변환. 없으면 SVG 는 대체 이미지가 된다 |
| D2Coding | 네이버 GitHub 릴리스 VER1.4.0 | Regular/Bold TTF 와 `OFL.txt` 를 `/usr/share/fonts/d2coding` 에 설치. Alpine 패키지 없음 |
| Python 의존성 | `uv sync --frozen --no-install-project` → `/opt/venv` | uv 는 빌드 시에만 마운트하고 이미지에 남기지 않는다. 기본 그룹(`dev`, `web`)도 설치한다 |
| HWPX 라이브러리 | PyPI `python-hwpx` (`pyproject.toml` 의존성) | 순수 Python. 의존성 `lxml` 은 musl 휠이 있어 Alpine 에서 컴파일 없이 설치된다 |
| 구문 강조 | PyPI `pygments` (`pyproject.toml` 의존성) | 순수 Python |

버전은 `ARG PLANTUML_VERSION`, `ARG MERMAID_CLI_VERSION`, `ARG D2CODING_VERSION` / `ARG D2CODING_DATE` 로 바꿀 수 있다.
D2Coding 은 시스템 폰트로만 등록한다. 다이어그램에서 쓰려면 mermaid 는 `fontFamily`, plantuml 은 `skinparam defaultFontName` 으로 지정한다.

## 실행 환경 변수

| 변수 | 값 | 이유 |
|------|------|------|
| `PATH` | `/opt/venv/bin`, `/opt/jre/bin` 우선 | `pytest`, `python` 이 venv 를, `plantuml` 이 `/opt/jre` 의 `java` 를 쓴다 |
| `PYTHONPATH` | `/work/src` | 마운트한 코드를 설치 없이 import |
| `PYTHONDONTWRITEBYTECODE` | `1` | 마운트 폴더에 `__pycache__` 를 만들지 않음 |
| `HOME` | `/tmp` | `--user` 실행 시에도 Chromium 이 쓸 수 있는 HOME |

## 사용법

```sh
docker build -t md2hwpx .

# 테스트 실행. --user 로 마운트 폴더에 root 소유 파일이 생기지 않게 한다.
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD":/work md2hwpx pytest -q -p no:cacheprovider
```

Python 의존성(`pyproject.toml`, `uv.lock`)이 바뀌면 이미지를 다시 빌드한다.

## 실행 스크립트 (`md2hwpx.sh`)

긴 `docker run` 명령 없이, 어느 폴더에서나 변환할 수 있게 하는 POSIX sh 스크립트.

```sh
/path/to/md2hwpx/md2hwpx.sh docs/guide.md [-o OUTPUT] [-t TEMPLATE]
```

- 이 저장소를 `/md2hwpx` 로 읽기 전용 마운트하고 `PYTHONPATH=/md2hwpx/src` 로 `python -m md2hwpx` 를 실행한다.
  그래서 변환할 문서가 있는 폴더에 코드가 없어도 된다.
  저장소는 스크립트 파일이 실제로 있는 폴더다: PATH 로 찾았거나 심볼릭 링크(`~/bin/md2hwpx`)로 실행해도 그 폴더를 마운트한다.
  `sh md2hwpx.sh` 처럼 이름만으로 실행하면 현재 폴더의 것이다.
- 현재 폴더와, 인자의 입력·출력·템플릿이 있는 폴더를 컨테이너 안의 **같은 절대 경로**에 마운트하고 작업 폴더(`-w`)도
  현재 폴더의 경로로 둔다. 그래서 인자는 고치지 않고 그대로 넘기며, 출력 경로와 경고의 `파일:줄` 도 호스트 경로로 나온다.
  - 입력: 파일이면 그 파일이 있는 폴더, 폴더면 그 폴더. 출력: 폴더면 그 폴더, 아니면 그 파일이 들어갈 폴더이고, 그 폴더가 없으면 있는 상위 폴더까지 올라간다
    (`/` 로 끝나는 없는 출력 폴더는 md2hwpx 가 상위 폴더까지 만드는데, 마운트 밖에 만들면 컨테이너와 함께 사라진다). 템플릿: 그 파일이 있는 폴더.
  - 경로는 `-o X`, `-oX`, `--output X`, `--output=X` (`-t` 도 같음)와 첫 번째 위치 인자(입력)에서 읽는다.
    값을 받는 경로 아닌 옵션(`--include`, `--chapter-start`)의 값은 입력으로 읽지 않으므로, 옵션을 입력보다 앞에 써도 된다.
  - 경로는 실제 경로(`cd -P`)로 바꿔 마운트하고, 같은 폴더는 한 번만 마운트한다 (Docker 는 같은 마운트 지점을 두 번 받지 않는다).
  - 없는 폴더는 마운트하지 않는다. 마운트하면 Docker 가 root 소유 빈 폴더를 만들기 때문이다. 그런 경로는 md2hwpx 가 오류를 낸다.
  - 인자가 공백을 담아도 되도록 배열 없이 위치 인자(`set --`)로 `docker run` 인자를 만든다.
- 현재 폴더가 `/` 이면 그것은 마운트하지 않는다 (`/:/` 는 Docker 가 받지 않는다). 인자의 폴더가 `/` 여도 같다.
- `--user "$(id -u):$(id -g)"` 로 실행해 결과 파일이 root 소유가 되지 않게 한다.
- `-t` / `--template` 가 없으면 명령줄과 같이 현재 폴더의 `template.hwpx`, 없으면 내장 템플릿을 쓴다
  (마운트한 저장소의 `src/md2hwpx/template.hwpx`).
- 제한: 입력 문서의 이미지는 입력 폴더 또는 현재 폴더 안에 있어야 한다. 그 밖(`../images` 처럼 둘 다의 밖)은
  컨테이너에서 보이지 않아 없는 이미지로 경고하고 대체 이미지를 넣는다.
- 이미지 이름은 `md2hwpx` 로 고정이다 (`docker build -t md2hwpx .` 로 만든 이미지).

## 단독 실행 스크립트 (`md2hwpx-standalone.sh`)

저장소 없이 이 파일 하나만 복사해 어느 폴더에서나 변환하는 POSIX sh 스크립트. 마운트 방식은 [실행 스크립트](#실행-스크립트-md2hwpxsh) 와 같고,
다른 점은 아래와 같다.

```sh
/어디든/md2hwpx-standalone.sh INPUT [-o OUTPUT] [-t TEMPLATE] [--include-draft] [--include PATTERN ...] [--chapter-start N]
```

| | `md2hwpx.sh` | `md2hwpx-standalone.sh` |
|---|---|---|
| 이미지 | `md2hwpx` (`dev`) | `md2hwpx-web:latest` (`web`), `MD2HWPX_IMAGE` 로 바꿈 |
| 코드 | 저장소를 `/md2hwpx` 에 마운트 | 이미지 안의 `/app/src`. 스크립트 옆의 `src/` 는 보지 않는다 |
| 필요한 것 | 저장소 전체 | 이 파일 하나 (와 선택적으로 옆에 둔 `template.hwpx`) |
| 템플릿 기본값 | 현재 폴더의 `template.hwpx` → 내장 템플릿 | 스크립트 옆의 `template.hwpx` → 이미지의 내장 템플릿 (stderr 에 알림) |

- 스크립트 위치는 PATH 로 찾았거나 심볼릭 링크여도 실제 파일의 폴더로 구한다. 템플릿을 그 옆에서 찾기 때문이다.
- 이미지가 없으면 실행 전에 `docker image inspect` 로 알아채고 `build-images.sh` 로 빌드하라고 안내한다.
  docker 명령이 없으면 `docker not found` 로 끝내고, inspect 가 실패한 까닭(데몬이 꺼져 있음 등)은 docker 의 메시지 그대로 보여 준다.
- `-t` 로 준 템플릿이 파일이 아니면 실행 전에 오류로 끝낸다 (Docker 가 만든 빈 폴더에 대한 엉뚱한 오류를 막는다).
- 템플릿 기본값은 `-t` 로 붙여 넘긴다. 그래서 현재 폴더의 `template.hwpx` 가 이기지 않는다.
- `/` 로 끝나는 출력 폴더는 호스트에서 먼저 만든다.
- 인자 없이 또는 `-h` 로 실행하면 md2hwpx 의 도움말 아래에 예와 `--include` 패턴을 따옴표로 감싸라는 안내를 붙인다.
  도움말이 인자 오류로 끝나면 안내 없이 그 종료 코드로 끝난다.
- `--platform linux/amd64` 로 실행한다. 그래서 이미지가 amd64 여야 한다: arm64 호스트에서 빌드한 이미지로는
  Docker 가 amd64 이미지를 내려받으려다 `pull access denied for md2hwpx-web` 로 실패한다.
- 현재 폴더가 `/` 이면 그것은 마운트하지 않는다.

## 빌드 스크립트 (`build-images.sh`)

이미지를 빌드할 때마다 그날 날짜 태그를 남겨, 이전 이미지로 되돌릴 수 있게 하는 POSIX sh 스크립트.

```sh
/path/to/md2hwpx/build-images.sh
```

- 저장소 폴더로 옮겨 `dev` 이미지(`docker build -t md2hwpx .`)와 `web` 이미지(`docker compose build web`)를 빌드한 뒤,
  각각의 `latest` 에 `<YYMMDD>` 태그(`date +%y%m%d`, 예: `md2hwpx:261030`, `md2hwpx-web:261030`)를 붙인다.
  어느 폴더에서나 실행할 수 있다. 두 이미지는 `tools` 단계를 함께 쓰므로 공통 부분은 한 번만 빌드된다.
- 같은 날 다시 빌드하면 그날 태그를 새 이미지로 옮긴다. 이전 날짜 태그는 그대로 남는다.
- 빌드만 한다. 실행 중인 웹 서비스는 `docker compose up -d` 로 바꾼다. 중간에 실패하면 거기서 멈추고 태그를 붙이지 않는다.
- 바뀐 것이 없어 모든 단계가 캐시돼도 이미지 ID 는 빌드마다 바뀔 수 있다. 빌드 기록(attestation)에 빌드 시각이 들어가기 때문이며,
  레이어는 같다.

## 검증 기준

| 항목 | 방법 |
|------|------|
| 도구 설치 | 컨테이너에서 `mmdc --version`, `plantuml -version` |
| python-hwpx | 컨테이너에서 PNG 를 넣은 HWPX 를 저장하고 다시 열기, `hwpx-validate` 통과 |
| 전체 테스트 | root 와 `--user` 두 방식 모두 skip 없이 통과 |
| D2Coding | `fc-list` 에 Regular/Bold 가 보이고, 폰트를 지정한 두 다이어그램이 고정폭으로 그려짐 |
| 한글 렌더링 | 한글 라벨을 가진 mermaid / plantuml 다이어그램 PNG 를 눈으로 확인 |
| 실행 스크립트 | 저장소 밖 폴더에서 다이어그램이 있는 문서 변환, `--include`·`--chapter-start` 를 입력 앞에 써도 입력 폴더 마운트, 현재 폴더 밖의 입력(파일·폴더)·출력(폴더·파일)·템플릿, 공백 있는 경로, `-o` 의 네 표기, `/` 로 끝나는 없는 출력 폴더(중첩)는 호스트에 사용자 소유로 생김, 상위 폴더가 없는 출력 파일은 오류이고 폴더가 생기지 않음, 인자 없이 도움말, 내장 템플릿 자동 사용. 가짜 `docker` 로 하는 자동 테스트(`tests/test_scripts.py`): 심볼릭 링크로 실행해도 저장소 마운트, `/` 에서 실행하면 `/:/` 없음, 이름만으로 실행 |
| 단독 실행 스크립트 | 저장소 밖에 복사해 실행, 스크립트 옆 템플릿 우선·없으면 이미지 템플릿과 stderr 안내, 없는 이미지·없는 `-t` 템플릿은 실행 전 오류, 인자 없이·`-h` 의 도움말 아래 안내. 자동 테스트: 이름만으로 실행, docker 없으면 `docker not found` |
| 빌드 스크립트 | 저장소 밖 폴더에서 실행, 두 이미지 모두 `latest` 와 날짜 태그가 같은 이미지(같은 레이어) |
| 마운트 폴더 오염 없음 | 실행 후 프로젝트 폴더에 core 덤프, `?` 폴더 등 새 파일이 없음 |
