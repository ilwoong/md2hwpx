# 웹 서비스

## 목적

브라우저에서 Markdown 을 올려 HWPX 파일을 내려받는다. 명령줄과 같은 변환(`md2hwpx.cli.convert_input`)을 쓴다.
다이어그램 도구가 필요하므로 [docker.md](docker.md) 의 `web` 이미지로 실행한다.

## 실행

```sh
docker compose up -d --build        # http://localhost:8000
# 또는
docker build --target web -t md2hwpx-web .
docker run --rm -p 8000:8000 md2hwpx-web
```

로컬에서는 `uv run uvicorn md2hwpx.web:app` (다이어그램은 `mmdc`, `plantuml` 이 PATH 에 있을 때만).

## 구성

| 파일 | 역할 |
|------|------|
| `src/md2hwpx/web.py` | FastAPI 앱 (`md2hwpx.web:app`) |
| `src/md2hwpx/oauth.py` | [GitLab·Gitea 로그인](#gitlabgitea-로그인-oauth2) (OAuth2) |
| `src/md2hwpx/static/index.html` | 변환 페이지. 외부 리소스 없이 한 파일 |
| `compose.yaml` | `web` 이미지를 빌드해 8000 번 포트로 실행. `.env` 가 있으면 환경 변수로 읽는다. `/tmp` 는 tmpfs (1GB 까지) |
| `src/md2hwpx/static/md2hwpx-remote.py` | 명령줄에서 웹 서비스로 변환하는 스크립트. 페이지에서 내려받는다 ([명령줄 클라이언트](#명령줄-클라이언트-md2hwpx-remotepy)) |
| `.env.example` | 업로드 크기 제한과 로그인 설정의 견본. `.env` 로 복사해 채운다 (`.env` 는 커밋하지 않는다) |

의존성은 `pyproject.toml` 의 `web` 그룹(`fastapi`, `uvicorn`, `python-multipart`)이다.
`[tool.uv] default-groups` 에 넣어 `uv sync` 와 Docker 이미지에 함께 설치한다.

## 변환 페이지

`static/index.html`. `GET /` 가 내준다 ([API](#api)).

- 입력 방식(파일 / zip / git 저장소)을 탭으로 고른다. 네 번째 탭 "스크립트" 는 입력 방식이 아니라 명령줄 클라이언트를 내려받는 곳이다. 탭마다 꼭 필요한 입력은 하나(파일, zip 파일, 저장소 주소)이고,
  비어 있으면 브라우저가 제출을 막는다. 보이지 않는 탭의 입력은 검사하지 않는다.
- 나머지 입력은 접어 둔 "선택 옵션" 에 있다: 브랜치·태그·커밋(git), 변환할 경로·파일 이름 패턴·draft 파일도 변환(zip·git),
  시작 장 번호, 템플릿 HWPX 바꾸기.
  템플릿 안내에는 필요한 스타일(개요 1~6, 본문, 바탕글, 표그림 제목)과, 있으면 쓰는 `코드블록` 스타일
  (코드블록 서식, 문장 안 코드 글꼴, 없으면 D2Coding), `글머리표 1`, `글머리표 2`, … 스타일(글머리표 목록의 단계별 모양),
  `차례 1`~`차례 3`·`차례 제목` 스타일(차례 항목의 수준별 모양과 제목)을 적는다.
- 파일 탭은 고른 파일의 개수와 크기, md 이름(이어 붙이는 순서: 변환과 같은 이름 순, `2.md` → `10.md`), 이미지 이름을 보여 준다. 제한을 넘으면 오류 색으로 알린다.
  파일을 다시 고르면 앞의 선택을 바꾼다 (더하지 않는다).
- 변환하는 동안 지난 시간을 초로 보여 준다. 끝나면 응답의 `filename` 이름으로 내려받는다.
- 실패하면 `detail` 메시지를 보여 준다: 한 입력 때문이면 그 입력 아래에, 아니면 버튼 아래에 ([API](#api) 의 `POST /convert` 실패).
- 로그인하러 떠날 때 저장소 주소·브랜치·경로·패턴을 브라우저의 `sessionStorage` 에 두었다가, 돌아오면 git 저장소 탭을 고르고
  그 값을 되살린다. 브랜치·경로·패턴 중 적은 것이 있으면 "선택 옵션" 을 펼친다.

## API

### `GET /`

변환 페이지 (`static/index.html`). 페이지의 `{{MAX_UPLOAD_MB}}` 자리에 업로드 크기 제한(MB)을 채워 보낸다.
`{{BUILD}}` 자리(제목 옆)에는 `web` 이미지를 빌드한 날짜를 `2026-11-17 빌드` 처럼 채운다. Dockerfile 이 빌드할 때
`static/build-date` 에 한국 시간 날짜를 적어 둔 것이다. 이미지 밖(로컬 실행)에는 그 파일이 없어 날짜를 보여 주지 않는다.
코드가 바뀌지 않아 그 층이 빌드 캐시에서 오면 날짜도 그대로다 (그 내용의 이미지를 처음 빌드한 날).

페이지의 동작은 [변환 페이지](#변환-페이지).

### `GET /md2hwpx-remote.py`

[명령줄 클라이언트](#명령줄-클라이언트-md2hwpx-remotepy)를 내려준다. `Content-Disposition: attachment; filename="md2hwpx-remote.py"`.
페이지의 "스크립트" 탭에 이 주소의 링크와 사용법이 있다. 사용법의 `--server` 에는 페이지가 열린 주소를 채워 보여 준다.
이 탭에는 "선택 옵션" 과 변환 버튼이 없다.

### `GET /template`

기본 템플릿(내장 템플릿 `src/md2hwpx/template.hwpx`, `template` 을 비우고 변환할 때 쓰는 것)을 내려준다.
`Content-Type: application/hwp+zip`, `Content-Disposition: attachment; filename="template.hwpx"`.
변환 페이지의 "선택 옵션" 에 이 주소로 내려받는 링크가 있다.

### `POST /convert`

`multipart/form-data`.

| 필드 | 값 |
|------|------|
| `source` | `files`, `zip`, `git` 중 하나 (필수) |
| `files` | `source=files`: md 와 이미지 파일들 (여러 개). 파일 이름만 쓰고 폴더는 버린다 |
| `archive` | `source=zip`: zip 파일 |
| `repo` | `source=git`: `http://` 또는 `https://` 저장소 주소 (폐쇄망의 http 저장소 포함) |
| `ref` | `source=git`: 브랜치, 태그 또는 커밋의 전체 해시 40자 (선택, 비우면 기본 브랜치) |
| `path` | `zip`·`git`: 변환할 md 파일 또는 폴더의 상대 경로 (선택) |
| `template` | 템플릿 HWPX (선택, 비우면 내장 템플릿 `src/md2hwpx/template.hwpx`) |
| `include` | `zip`·`git`: 쉼표로 나눈 파일 이름 패턴 (선택). 명령줄 `--include` 처럼 이름이 하나에 맞는 `.md` 파일만 변환. 페이지의 "파일 이름 패턴" |
| `chapter_start` | 캡션의 첫 장 번호, 1 이상의 정수 (선택, 비우면 1). 명령줄 `--chapter-start`. 페이지의 "시작 장 번호" |
| `include_draft` | `zip`·`git`: `true` 면 front matter 에 `draft: true` 가 있는 파일도 변환 (선택, 기본 `false`). 페이지의 "draft 파일도 변환" |

- 성공: `200`, `Content-Type: application/json`,
  `{"filename": "<이름>.hwpx", "warnings": ["<경고>", ...], "hwpx": "<HWPX 파일의 base64>"}`.
  - 넣을 수 없는 이미지(없는 파일, 읽을 수 없는 형식 등)는 대체 이미지로, 템플릿에 없는 스타일의 custom-style div 는 `본문` 으로
    변환하고, `warnings` 에 경고를 하나씩 담는다
    (`docs/a.md:3: 이미지 파일이 없어 대체 이미지를 넣었습니다: img/b.png`,
    `docs/a.md:7: 템플릿에 '요약문' 문단 스타일이 없어 본문 스타일로 넣었습니다`).
    페이지가 내려받기 안내 아래에 경고 색으로 보여 준다. 경고가 없으면 빈 목록이다.
  - 파일과 경고를 본문에 함께 담는다: 경고는 문서에 따라 수백 개가 될 수 있는데, 헤더는 프록시가 몇 KB 까지만 받는다.
    페이지와 명령줄 클라이언트가 `hwpx` 를 풀어 `filename` 으로 저장한다.
- 실패: `400` (업로드 크기 초과는 `413`), `{"detail": "<한국어 메시지>"}`.
  오류가 폼의 한 입력 때문이면 `X-Md2hwpx-Field` 헤더에 그 입력의 이름(`files`, `archive`, `repo`, `ref`, `path`,
  `include`, `include_draft`, `chapter_start`, `template`)을 담고, 페이지는 오류를 그 입력 아래에 보여 준다.
  문서 내용의 오류(메시지에 파일과 줄 번호가 있다)에는 헤더가 없고, 페이지는 버튼 아래에 보여 준다.
  `source` 가 없거나 `include_draft` 가 참·거짓이 아닌 등 폼 값 자체가 틀리면 FastAPI 의 `422` (`detail` 은 영어 오류 목록)다.
  페이지는 이런 요청을 보내지 않는다.
  메시지와 경고의 경로는 서버 임시 폴더가 아니라 올린 내용의 맨 위 폴더 기준이다.

## 입력 처리

요청마다 임시 폴더를 만들고, 그 안의 `input/` 을 맨 위 폴더(root)로 삼는다. 응답 후 지운다.
`compose.yaml` 은 `/tmp` 를 tmpfs 로 마운트해 임시 폴더가 메모리에만 있게 한다: 변환 중 프로세스가 강제로 끝나
지우지 못한 폴더도 컨테이너가 다시 시작되면 남지 않는다.
tmpfs 는 1GB 까지다 (`size=1g`): 올린 파일과 받은 git 저장소가 그보다 크면 그 요청만 공간 부족으로 실패한다.

- `files`: 올린 파일을 root 에 나란히 저장한다. 이미지는 파일 이름으로 찾으므로 `![](a.png)` 처럼 써야 한다.
- `zip`: root 에 압축을 푼다.
  - UTF-8 플래그가 없는 항목 이름은 cp949 로 읽는다 (한국어 Windows 의 zip). cp949 로 읽을 수 없으면 zipfile 기본(cp437)대로 둔다.
  - 항목 이름의 `\` 는 `/` 로 읽는다 (폴더를 `\` 로 나눠 쓰는 Windows 도구의 zip).
  - 암호가 걸렸거나, zip 이 아니거나, 압축 데이터가 깨졌으면 오류.
  - 저장(Stored)·Deflate 가 아닌 방식(bzip2, LZMA)으로 압축한 항목이 있으면 오류. zipfile 이 그런 항목은 달라는 양과 상관없이
    통째로 풀어, 푼 크기 제한이 듣지 않기 때문이다.
  - 파일로 풀 수 없는 항목(같은 이름의 파일이 있는 자리의 폴더, 폴더 자신을 가리키는 이름, 너무 긴 이름)은 오류.
- `git`: `git clone --depth 1 [--branch <ref>]` 로 root 에 받고 `.git` 을 지운다. 제한 시간 120 초 (git 명령마다).
  - `ref` 를 주고 받기에 실패하면 `git ls-remote` 로 저장소가 응답하는지 본다. 응답하면 `ref` 가 틀린 것이므로
    오류를 `ref` 입력의 것으로 알리고 로그인 안내는 붙이지 않는다. 응답하지 않으면 `repo` 입력의 것이다.
  - `ref` 가 16진수 40자면 커밋이다. `clone --branch` 는 커밋을 받지 못하므로 `git init` → `git fetch --depth 1 -- <repo> <해시>`
    → `git checkout FETCH_HEAD` 로 그 커밋 하나만 받는다. 서버는 짧은 해시로 받기를 허용하지 않으므로 커밋은 전체 해시로 지정한다.
  - 받기에 실패했고 `ref` 가 짧은 해시 모양(16진수 4~39자)이면 오류 끝에 `커밋은 전체 해시(40자)로 지정하세요.` 를 붙인다.
    그 모양을 미리 거부하지 않는 것은 `20261031` 처럼 숫자로 된 태그·브랜치도 있기 때문이다.
  - `GIT_TERMINAL_PROMPT=0` 이라 인증이 필요한 저장소는 기다리지 않고 실패한다.
  - 로그인한 서버의 저장소면 사용자 토큰으로 받는다 ([GitLab·Gitea 로그인](#gitlabgitea-로그인-oauth2)).

변환할 대상:

- `path` 가 있으면 root 아래의 그 파일 또는 폴더. `.` 처럼 root 자신이면 `path` 가 없는 것과 같다.
- 없으면, root 에 폴더 하나만 있을 때(폴더를 압축한 zip) 그 폴더로 들어간 뒤,
  `.md` 가 하나면 그 파일, 아니면 그 폴더 (명령줄의 폴더 입력처럼 바로 안의 `.md` 를 이름 순으로 이어 붙인다).
- 초안: `zip`·`git` 은 명령줄처럼 `draft: true` 파일을 빼고 변환한다 ([markdown-conversion.md](markdown-conversion.md#초안-draft) 의 "초안").
  `include_draft` 가 `true` 면 포함한다. 남는 파일이 없으면 `변환할 .md 파일이 모두 draft 입니다 ('draft 파일도 변환' 을 켜세요): <경로>`.
  `files` 는 올린 파일을 사용자가 고른 것이므로 초안도 늘 변환한다.
- 파일 이름 패턴: `zip`·`git` 은 `include` 의 패턴에 맞는 파일만 남긴 뒤 초안을 뺀다. `files` 는 패턴을 쓰지 않는다.
  맞는 파일이 없으면 `'<패턴>' 에 맞는 .md 파일이 없습니다: <경로>`.
- 시작 장 번호: 1 이상의 정수가 아니면 `시작 장 번호는 1 이상의 정수여야 합니다: <값>`.
- 내려받는 파일 이름: 대상이 파일이면 확장자를 뺀 이름, 폴더면 `path` 의 마지막 이름,
  `path` 가 없으면 zip 파일 이름 / 저장소 이름 / 처음 올린 md 이름 (없으면 `document`).

## 명령줄 클라이언트 (`md2hwpx-remote.py`)

md2hwpx 도 Docker 도 없는 곳에서 웹 서비스에 변환을 맡긴다. 표준 라이브러리만 쓰는 한 파일이다 (Python 3.9 이상).
웹 서비스가 `GET /md2hwpx-remote.py` 로 내주려고 패키지의 `static/` 에 둔다 (`web` 이미지에는 `src/` 만 들어간다).

```sh
md2hwpx-remote.py INPUT [-o OUTPUT] [-t TEMPLATE] [--include-draft] [--include PATTERN ...] [--chapter-start N] [--server URL]
```

- INPUT 은 md 파일 또는 폴더(바로 안의 `.md` 파일). 그 md 와 그것이 쓰는 이미지 파일을 zip 으로 묶어
  `POST /convert` 에 `source=zip` 으로 보낸다. 옵션은 같은 이름의 폼 필드로 넘긴다 (`--include` 여러 개는 쉼표로 이어서).
- zip 의 맨 위 폴더는 INPUT 과 그 md 가 쓰는 이미지를 모두 담는 가장 가까운 폴더다. 그래서 `../shared/a.png` 처럼
  md 폴더 밖의 이미지도 보낸다. INPUT 의 위치는 `path` 로 알린다 (맨 위 폴더가 INPUT 이면 비운다).
  없는 이미지의 경로도 맨 위 폴더를 정할 때 넣는다: 서비스는 올린 폴더 밖의 이미지는 거부하고, 없는 이미지는 경고만 하기 때문이다.
- 이미지는 `![..](경로)` 와 `[이름]: 경로` 에서 찾는다. 코드블록과 코드 스팬 안, 주소(`http:` 등)·절대 경로는 뺀다.
  서비스의 파서보다 거칠게 읽는다: 이미지가 아닌 것을 이미지로 보면 파일 하나를 더 보낼 뿐이고,
  놓친 이미지는 서비스가 "이미지 파일이 없어" 경고로 알려 준다. `[이름]: 경로` 는 링크의 것일 수도 있어 파일이 있을 때만 보낸다.
- 주의: 문서가 경로를 적은 파일은 있으면 어디에 있든, 이미지가 아니어도 서비스로 보낸다. `![](../../비밀/키.txt)` 처럼
  md 폴더 밖을 가리켜도 zip 에 담고 맨 위 폴더를 거기까지 넓힌다 (절대 경로만 뺀다). 남이 쓴 문서를 보낼 때는 먼저
  이미지 경로를 확인한다 (2026-12-03 코드 리뷰에서 확인하고 두기로 함).
- 서비스 주소: `--server`, 환경 변수 `MD2HWPX_SERVER`, `http://localhost:8000` 순. 응답을 600 초까지 기다린다.
- 저장 위치와 이름은 명령줄과 같다 (`<입력 이름>.hwpx`, 있으면 `-1`, `-2`…, `/` 로 끝나는 `-o` 는 폴더).
  저장한 경로를 출력하고, 경고는 `md2hwpx-remote: 경고: …` 로 stderr 에 출력한다.
  저장할 폴더가 없으면 보내기 전에 오류로 끝낸다 (변환을 마친 뒤 결과를 잃지 않게).
- 실패하면 서비스의 `detail` 을 stderr 에 출력하고 종료 코드 1 (연결 실패, 없는 입력·템플릿도 1). 옵션 오류는 argparse 의 2.
  200 응답이 서비스의 것이 아니어도(프록시의 로그인 페이지 등: JSON 이 아니거나 `hwpx` 가 없음) 종료 코드 1 이다.

## GitLab·Gitea 로그인 (OAuth2)

폐쇄망의 GitLab·Gitea 비공개 저장소를, 페이지에서 로그인한 사용자의 권한으로 받는다.
웹 서비스를 각 서버에 OAuth2 애플리케이션으로 등록하고 그 값을 환경 변수로 준다 (`.env.example`).

| 환경 변수 | 값 |
|------|------|
| `MD2HWPX_BASE_URL` | 웹 서비스 주소. 브라우저가 접속하는 주소이며, 콜백 주소와 로그인 뒤 돌아갈 주소를 만든다 |
| `MD2HWPX_GITLAB_URL`, `_CLIENT_ID`, `_CLIENT_SECRET` | GitLab 주소와 애플리케이션 값. scope `read_repository` |
| `MD2HWPX_GITEA_URL`, `_CLIENT_ID`, `_CLIENT_SECRET` | Gitea 주소와 애플리케이션 값. scope `read:repository` |

- 서버마다 세 값과 `MD2HWPX_BASE_URL` 이 모두 있어야 그 서버의 로그인이 켜진다. 하나도 없으면 지금처럼 로그인 없이 동작한다.
- 콜백 주소(애플리케이션의 Redirect URI): `<MD2HWPX_BASE_URL>/oauth/gitlab/callback`, `<MD2HWPX_BASE_URL>/oauth/gitea/callback`.
- 주소 조건 (설정 절차와 증상별 원인은 [설정 절차](#설정-절차), [증상별 원인](#증상별-원인)):
  - `MD2HWPX_BASE_URL` 은 사용자가 접속하는 주소와 글자 그대로 같아야 한다. 다르면 서버가 Redirect URI 를 거부하거나,
    세션 쿠키가 콜백으로 이어지지 않아 `state` 확인에 실패한다.
  - `MD2HWPX_GITLAB_URL`·`MD2HWPX_GITEA_URL` 은 브라우저(로그인 화면)와 컨테이너(토큰 요청, clone) 양쪽에서 접속되어야 한다.
    컨테이너 안의 `localhost` 는 웹 서비스 자신이다.
  - 저장소 주소가 이 서버 주소로 시작해야 토큰을 붙이므로, 같은 서버라도 IP 와 도메인을 섞어 쓰면 로그인하지 않은 것처럼 받는다.
- 흐름 (authorization code):
  1. 페이지의 git 탭이 `GET /auth` 로 서버 목록과 로그인 여부를 보여 준다. 설정한 서버가 없으면 로그인 안내도 보이지 않는다.
  2. `GET /login/{gitlab|gitea}` → 서버의 로그인·승인 화면 (GitLab `/oauth/authorize`, Gitea `/login/oauth/authorize`).
  3. 서버가 `GET /oauth/{name}/callback?code&state` 로 돌려보내면, `state` 를 확인하고 code 를 토큰으로 바꾼다
     (GitLab `/oauth/token`, Gitea `/login/oauth/access_token`). 그 뒤 `<MD2HWPX_BASE_URL>/` 로 돌아간다.
     실패하면 `/?login_error=<메시지>` 로 돌아가 페이지가 메시지를 보여 준다.
  4. `POST /logout/{name}`: 그 서버의 토큰을 잊는다.
- clone: 저장소 주소가 로그인한 서버 주소 + `/` 로 시작하면, `http.extraHeader` 로
  `Authorization: Basic base64("oauth2:<토큰>")` 을 붙인다. GitLab·Gitea 모두 OAuth2 토큰을 HTTP Basic 의 비밀번호로 받는다.
  로그인하지 않았으면 인증 없이 받고, 실패하면 오류 메시지에 그 서버에 로그인하라는 안내를 붙인다.
- 토큰이 만료되면(GitLab 기본 2시간, Gitea 기본 1시간) 로그인하지 않은 것으로 보고 다시 로그인하게 한다. 토큰 갱신(refresh)은 하지 않는다.
- 세션:
  - 쿠키 `md2hwpx_session`(HttpOnly, SameSite=Lax, 주소가 https 면 Secure)에는 랜덤 세션 id 만 담고,
    토큰은 서버 프로세스 메모리에 둔다.
  - 12시간 쓰지 않은 세션은 지운다. 토큰이 없는 세션(끝내지 않은 로그인)은 10분이고, 그 뒤에 돌아온 콜백은 거부한다.
  - 세션은 모두 10,000개까지이며 넘으면 토큰이 없는 세션부터, 그다음 가장 오래 쓰지 않은 것부터 지운다
    (지워지면 다시 로그인한다). 그래서 로그인을 시작만 하는 요청이 로그인한 사용자를 내보내지 못한다.
  - 메모리에 두므로 uvicorn 워커는 하나여야 한다 (지금 실행 방식). 서버를 다시 시작하면 모두 다시 로그인한다.
- 토큰 요청은 표준 라이브러리 `urllib` 로 보낸다 (의존성 추가 없음).

### 설정 절차

로그인을 쓰지 않으면 이 설정은 필요 없다. 공개 저장소는 로그인 없이 받는다.
아래 예는 웹 서비스를 `http://localhost:8000`, Gitea 를 `http://192.168.1.2:3000` 에서 쓰는 경우다.

**1. 주소 정하기**

- 웹 서비스 주소(`MD2HWPX_BASE_URL`): 사용자가 **브라우저 주소창에 입력하는 주소** 그대로. 뒤의 `/` 는 뺀다.
  `localhost` 와 `127.0.0.1` 도 서로 다른 주소로 취급되므로, 앞으로 접속할 쪽 하나로 정한다.
- GitLab·Gitea 주소: **브라우저와 md2hwpx 컨테이너 양쪽에서 접속되는 주소**.
  브라우저는 이 주소의 로그인 화면으로 이동하고, 컨테이너는 이 주소에서 토큰을 받고 저장소를 clone 한다.
  컨테이너 안의 `localhost` 는 md2hwpx 자신이므로 `http://localhost:3000` 은 쓸 수 없다. 호스트 IP 나 도메인을 쓴다.
  확인: `docker compose exec web wget -q -O- http://192.168.1.2:3000/api/v1/version` (Gitea) 이 버전을 보여 주면 된다.

**2. OAuth 애플리케이션 등록**

| | GitLab | Gitea |
|---|---|---|
| 메뉴 | 사용자 설정 > Applications. 관리자는 관리자 영역 > Applications (모든 사용자용) | 사용자 설정 > 애플리케이션 > OAuth2 애플리케이션 관리. 관리자는 사이트 관리 > 통합 > 애플리케이션 |
| Redirect URI | `<웹 서비스 주소>/oauth/gitlab/callback` | `<웹 서비스 주소>/oauth/gitea/callback` |
| 기밀(Confidential) | 켬 | 켬 (Confidential client) |
| Scope | `read_repository` 만 | 등록 화면에 없음 (로그인할 때 `read:repository` 를 요청) |
| 그 밖 | 관리자 영역에서 만들고 Trusted 를 켜면 승인 화면을 건너뜀 | |

Redirect URI 는 웹 서비스 주소와 **글자 그대로** 같아야 한다 (예: `http://localhost:8000/oauth/gitea/callback`).
등록하면 나오는 Client ID(GitLab: Application ID) 와 Client Secret 을 다음 단계에 쓴다. Secret 은 다시 볼 수 없으니 바로 옮겨 둔다.

**3. `.env` 작성**

```sh
cp .env.example .env
```

```sh
MD2HWPX_BASE_URL=http://localhost:8000
MD2HWPX_GITEA_URL=http://192.168.1.2:3000
MD2HWPX_GITEA_CLIENT_ID=<Client ID>
MD2HWPX_GITEA_CLIENT_SECRET=<Client Secret>
```

쓰지 않는 서버의 값은 비워 둔다.
`.env` 는 비밀 값이 들어 있어 커밋하지 않는다 (`.gitignore` 에 있음).

**4. 다시 실행**

```sh
docker compose up -d    # .env 를 바꾼 뒤에도 다시 실행해야 컨테이너에 반영된다
```

**5. 확인**

1. 웹 서비스 주소로 접속해 "git 저장소" 탭을 고르면 저장소 주소 아래에 `Gitea (http://192.168.1.2:3000): 로그인` 이 보인다.
   보이지 않으면 `.env` 의 값이 빠졌거나 다시 실행하지 않은 것이다.
2. "로그인" → Gitea 로그인·승인 → 페이지로 돌아와 `로그인됨 · 로그아웃` 으로 바뀐다.
3. 비공개 저장소 주소를 넣고 변환한다.

### 증상별 원인

| 증상 | 원인 |
|---|---|
| 로그인을 누르면 Gitea 의 `/oauth/authorize?...` 로 가서 404 | Gitea 값을 `MD2HWPX_GITLAB_*` 에 넣음. `MD2HWPX_GITEA_*` 로 옮기고, Gitea 앱의 Redirect URI 도 `/oauth/gitea/callback` 으로 고친 뒤 다시 실행 |
| 로그인을 누르면 GitLab 의 `/login/oauth/authorize?...` 로 가서 404 | 반대로 GitLab 값을 `MD2HWPX_GITEA_*` 에 넣음. `MD2HWPX_GITLAB_*` 로 옮김 |
| 로그인을 누르면 서버가 "redirect_uri 가 맞지 않는다" 는 오류를 보여 줌 | Redirect URI 와 `MD2HWPX_BASE_URL` 이 다름 (`localhost` / `127.0.0.1`, 포트, 끝의 `/` 등) |
| 로그인 후 "로그인 요청이 올바르지 않거나 오래되었습니다" | 로그인을 시작한 주소와 `MD2HWPX_BASE_URL` 이 달라 쿠키가 이어지지 않음. `MD2HWPX_BASE_URL` 로 접속해서 로그인 |
| 로그인 후 "토큰을 받지 못했습니다" | 컨테이너에서 서버 주소로 접속되지 않거나 Client Secret 이 틀림 |
| 변환 시 "비공개 저장소라면 … 로그인하세요" | 로그인하지 않았거나 토큰이 만료됨 (GitLab 2시간, Gitea 1시간). 다시 로그인 |
| 로그인했는데 이 안내 없이 변환이 실패함 | 그 사용자에게 저장소 읽기 권한이 없거나, 저장소 주소가 `.env` 의 서버 주소로 시작하지 않음 (예: 서버는 IP 로, 저장소는 도메인으로 적음) |

## 보안

변환 요청이 서버의 파일을 읽어 HWPX 에 담거나 다른 곳에 접속하지 못하게 한다.

전제: 내부망에서, 사용자를 인증하는 프록시(리버스 프록시 등) 뒤에서만 쓴다. 인터넷에 바로 내놓지 않는다.
아래 표는 요청이 서버의 파일이나 남의 토큰을 가져가지 못하게 하는 것까지다. 인증된 사용자가 서버의 디스크·메모리·프로세스를
많이 쓰게 만드는 것은 다 막지 않으며, 알고도 고치지 않은 것을 "제한" 에 적는다 (2026-12-03 코드 리뷰에서 확인하고 두기로 함).

| 위험 | 막는 방법 |
|------|------|
| 이미지 경로로 서버 파일 읽기 (`../x.png`, `/etc/x`, `%2E%2E/`) | 변환 전에 모든 md 의 이미지 경로(`source.image_paths`)를 풀어 root 밖이면 거부 |
| 심볼릭 링크 (git 저장소 안) | `core.symlinks=false` 로 받고, 남은 심볼릭 링크는 모두 지운다 |
| zip slip (`../evil.md`) | 푼 위치가 root 밖이면 거부 |
| `path` 로 root 밖 지정 | 풀어 root 밖이거나 없으면 거부 |
| git 의 `file://`, ssh, 로컬 경로 | 주소는 `http://`·`https://` 만. `-c protocol.allow=never -c protocol.https.allow=always -c protocol.http.allow=always` |
| 토큰을 다른 서버로 보내기 (설정과 다른 주소, `http://gitlab.internal.evil/`, `http://gitlab.internal@evil/`) | 저장소 주소가 설정한 서버 주소 + `/` 로 시작할 때만 토큰을 붙인다 |
| 토큰 노출 (프로세스 목록, git 오류 메시지) | 토큰은 명령줄·주소가 아니라 환경 변수(`GIT_CONFIG_COUNT`/`KEY`/`VALUE`)의 `http.extraHeader` 로 넘긴다 |
| 남의 로그인 끼워 넣기 (로그인 CSRF) | 로그인마다 랜덤 `state` 를 세션에 두고 콜백에서 맞춰 본다 |
| `ref` 를 git 옵션으로 넘기기 (`--upload-pack=…`) | 글자·숫자·`_` 로 시작하고 `./-` 만 더 허용. 주소 앞에 `--` |
| PlantUML `!include` 로 파일·URL 읽기 | 이미지에 `PLANTUML_SECURITY_PROFILE=SANDBOX` |
| 끝나지 않는 다이어그램으로 작업자 붙잡기 | 다이어그램마다 제한 시간 60 초, 넘으면 도구의 프로세스 그룹째 끝내고 400 |
| 큰 업로드·zip 폭탄 | 요청마다 디스크에 쓰는 양(올린 파일, zip 과 그것을 푼 파일, 템플릿의 합계) 50 MB (`MD2HWPX_MAX_UPLOAD_MB` 로 바꿈), zip 항목 2000 개 |
| 컨테이너 권한 | `nobody` 사용자로 실행 |

제한:

- 서버가 닿는 내부 주소로 clone 을 시도할 수 있다 (폐쇄망 http 저장소를 받으려고 허용한 것이기도 하다). 외부에 공개할 때는 네트워크에서 막는다.
- `http://` 는 암호화되지 않아, 받는 내용이 중간에서 바뀔 수 있다. 신뢰하는 망 안에서만 쓴다.
- 저장소 서버는 smart HTTP(GitLab, Gitea, Bitbucket 등 git 서버)여야 한다. 파일만 내주는 dumb HTTP 서버는
  `--depth 1` 을 지원하지 않아 받지 못한다.
- git 저장소는 받는 크기를 제한하지 않는다 (제한 시간만 있다).
- 동시 요청 수를 제한하지 않는다. 다이어그램 렌더링(Chromium, Java)은 요청마다 프로세스를 띄운다.
- 웹 서비스 자체의 인증은 없다 (로그인은 저장소를 받는 데만 쓴다). 위 전제대로 앞단(리버스 프록시 등)에서 접근을 제한한다.
- 업로드 크기 제한은 요청 본문을 다 받은 뒤에 센다. 프레임워크(Starlette)가 본문을 임시 파일로 받아 둔 다음이라,
  제한보다 큰 요청도 받는 동안은 서버의 디스크를 쓴다. 본문 크기는 앞단 프록시에서도 제한한다 (nginx 의 `client_max_body_size` 등).
- 템플릿은 올린 파일의 크기만 센다. python-hwpx 가 그 zip 을 메모리에 풀 때의 크기는 제한하지 않는다.
- 로그인한 서버가 저장소 요청을 다른 호스트로 리다이렉트하면 git 은 그 호스트에도 토큰 헤더(`http.extraHeader`)를 보낸다.
  설정한 GitLab·Gitea 서버와 그 서버가 리다이렉트하는 곳을 믿는다는 전제다.
- git 제한 시간을 넘기면 `git` 프로세스만 끝낸다. 그것이 띄운 `git-remote-http(s)` 는 접속이 끝날 때까지 남을 수 있다
  (다이어그램 도구와 달리 프로세스 그룹째 끝내지 않는다).
- `http://` GitLab·Gitea 에서는 토큰도 암호화되지 않고 오간다. 서버가 https 를 지원하면 https 주소를 쓴다.
- Gitea 1.19 미만 등 scope 를 모르는 버전은 `read:repository` 를 무시해 토큰 권한이 더 넓을 수 있다. 토큰은 clone 에만 쓴다.

## 검증 기준

| 항목 | 방법 |
|------|------|
| 파일 입력 | md + 이미지 → 그림이 든 HWPX, 한글 파일 이름, 없는 이미지의 대체 이미지와 경고(올린 이름 기준), 없는 스타일의 경고, 경고 없으면 빈 목록, 경고 300개도 모두 전달, UTF-8 이 아닌 md 거부, 파일마다 따로인 각주·링크 정의, md 없음 |
| zip 입력 | 폴더 하나를 압축한 zip 의 이름 순 합치기와 하위 폴더 이미지, `.md` 로 끝나는 폴더 제외, `path` 로 파일 고르기, `path=.` 의 파일 이름, cp949 이름, `\` 로 나눈 이름, zip 아님, 깨진 압축 데이터, Deflate 아닌 압축 거부, 파일로 풀 수 없는 항목 3가지 |
| git 입력 | clone 명령의 `--branch`, `--`, 프로토콜·심볼릭 링크 설정 (테스트는 `subprocess.run` 을 대신함), `.git` 제거, 커밋 해시의 init·fetch·checkout 명령, 짧은 해시 모양 ref 실패 시 전체 해시 안내 |
| 보안 | root 밖 이미지 3가지, zip slip, root 밖 `path`, http(s) 아닌 주소 4가지, 옵션 모양의 `ref`, 심볼릭 링크 제거(받은 저장소 안의 링크 포함), 업로드 크기 제한, zip 항목 수와 푼 크기 제한, git 의 `GIT_TERMINAL_PROMPT=0` 과 제한 시간, 시스템이 거부하는 이름(너무 긴 파일 이름, NUL 이 든 이미지 경로·저장소 주소)은 400 |
| 로그인 | 설정한 서버만 목록에 나옴, 로그인 이동 주소(client_id·redirect_uri·scope·state), 쿠키 속성, `state` 없음·다름 거부, 10분 넘긴 콜백 거부, 사용자 거절, 토큰 요청 형식과 토큰 없는 응답, 로그아웃, 브라우저마다 세션, 세션 수 제한에서 토큰 없는 세션부터 지움 |
| 로그인 clone | 토큰을 환경 변수 헤더로 넘기고 명령줄에 없음, 다른 서버·이름이 이어지는 주소·사용자명 속임·다른 scheme 에는 안 보냄, 로그인 안 했으면 안내, 만료 토큰 안 씀. 가짜 GitLab(OAuth + 토큰을 요구하는 smart HTTP git)과 uvicorn 으로 로그인부터 변환까지 |
| 템플릿 | 올린 템플릿으로 변환, HWPX 가 아닌 템플릿(zip 이 아닌 것, 다른 zip)은 오류, `GET /template` 가 내장 템플릿 그대로·내려받기 헤더, 페이지에 그 링크 |
| 오류의 입력 | 오류마다 `X-Md2hwpx-Field` 의 입력 이름 (문서 내용의 오류에는 없음), 크기 초과의 입력 이름, git 받기 실패가 저장소가 응답하면 `ref`·아니면 `repo` |
| 크기 제한·빌드 날짜 | 페이지에 제한 값이 채워짐, 빌드 날짜 파일이 있으면 제목 옆에 날짜·없으면 비움 |
| 명령줄 클라이언트 | 이미지 찾기(코드·주소·절대 경로 제외, 공백·퍼센트 경로, 참조 정의), 파일·폴더 입력의 맨 위 폴더와 보낼 파일, 덮어쓰지 않는 출력 이름, 서비스로 변환해 md 폴더 밖 이미지 포함·없는 이미지 경고, 서비스 오류 표시, 스크립트 내려받기와 페이지의 탭 (`tests/test_remote.py`). 서비스의 것이 아닌 200 응답 3가지, 없는 저장 폴더는 보내기 전 오류 |
| 컨테이너 | `docker compose up` 후 세 입력 방식 모두 다이어그램 포함 변환, PlantUML `!include /etc/passwd` 실패, `nobody` 실행 |
| 페이지 | 헤드리스 Chromium 으로 파일 올려 내려받기, 탭 전환, 오류 메시지 표시. 실제 환경에서 볼 것은 [remaining-work.md](remaining-work.md) 의 3 |
