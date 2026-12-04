# 다이어그램 코드블록 → PNG 변환

## 목적

HWPX는 mermaid / plantuml 문법을 직접 표시할 수 없다.
따라서 변환 전에 Markdown 안의 다이어그램 코드블록을 PNG 이미지로 렌더링하고,
코드블록을 이미지 참조로 바꾼다. 이후 단계(HWPX 생성)는 일반 이미지로 다루면 된다.

## 범위

- 포함: ` ```mermaid `, ` ```plantuml ` 펜스 코드블록 감지, PNG 렌더링, 코드블록 → `![](경로)` 치환.
- 제외: HWPX 생성, SVG 등 다른 출력 형식, 원격 렌더링 서버(Kroki, PlantUML 서버) 사용.

## 외부 의존성

렌더링은 로컬 CLI 도구를 subprocess 로 호출한다.

| 언어 | 명령 | 설치 |
|------|------|------|
| mermaid | `mmdc -i - -o <out.png>` (stdin 입력) | `npm install -g @mermaid-js/mermaid-cli` (Chrome/puppeteer 필요) |
| plantuml | `plantuml -tpng -pipe` (stdin → stdout) | PlantUML jar + Java. `plantuml` 실행 스크립트가 PATH 에 있어야 함 |

명령이 PATH 에 없으면 `DiagramError` 를 발생시킨다.
두 도구가 모두 설치된 실행 환경은 [docker.md](docker.md) 의 이미지로 제공한다.

## 코드블록 감지 규칙

HWPX 변환과 같은 Markdown 파서(`md2hwpx.parser.PARSER`, markdown-it-py)로 펜스 코드블록을 찾는다.
그래서 변환기가 코드블록으로 읽는 것과 다이어그램으로 감지하는 것이 항상 같다.

1. 펜스 코드블록(` ``` ` 또는 `~~~`)이 대상이다. 목록 항목과 인용문 안의 코드블록도 포함한다.
   4칸 들여쓴 코드블록은 info string 이 없으므로 대상이 아니다.
2. info string 의 첫 단어가 `mermaid` 또는 `plantuml` 이면 대상이다 (대소문자 구분 없음).
3. 닫는 펜스가 없으면(파서는 문서·컨테이너 끝까지 코드로 읽는다) 대상에서 제외하고 원문을 그대로 둔다.
   닫는 펜스인지는 파서가 읽은 대로 정한다: 4칸 들여쓴 ` ``` ` 는 코드의 한 줄이지 닫는 펜스가 아니다.
4. 다른 언어의 코드블록 안에 있는 ` ```mermaid ` 줄은 감지하지 않는다.

## 출력 파일 규칙

- 파일명: `<언어>-<코드 SHA-256 앞 12자리>.png` (예: `mermaid-3f2a9c1b0d4e.png`).
  같은 코드는 같은 파일명이 되므로 중복 렌더링을 피할 수 있다.
- 출력 폴더는 호출자가 지정하며, 없으면 생성한다.
- 이미 같은 이름의 파일이 있으면 렌더링을 생략한다.

## 치환 규칙

코드블록 전체(펜스 포함)를 이미지 한 줄로 바꾸고, 그 앞뒤에 빈 줄을 둔다.

```
<빈 줄>
<prefix>![](<image_path>)
<빈 줄>
```

`<prefix>` 는 여는 펜스 줄에서 펜스 앞에 있던 글자(들여쓰기, 목록 표지, `> `)다.
그래서 이미지 줄이 코드블록이 있던 목록 항목이나 인용문 안에 그대로 남는다.

빈 줄은 이미지가 코드블록처럼 따로 선 블록으로 남게 한다. 코드블록은 앞뒤에 무엇이 있든 제 블록이지만 글 한 줄은 아니어서,
빈 줄이 없으면 바로 뒤의 `---` 가 이미지 줄을 헤딩으로 만들고(그림이 사라진다), 들여쓴 줄이 이미지 문단에 붙고,
바로 앞의 표·목록 항목이 이미지 줄을 제 것으로 읽는다. 인용문 안이면 빈 줄도 `>` 를 달아 인용문 안에 둔다.
`<prefix>` 에 목록 표지가 있으면(이미지가 항목의 첫 줄) 앞의 빈 줄은 두지 않는다. 빈 항목이 되기 때문이다.

`<image_path>` 는 `link_base` 인자가 주어지면 그 폴더 기준 상대 경로, 없으면 출력 폴더 기준 파일명이다.
경로 구분자는 항상 `/` 를 사용하고, 공백·괄호 같은 글자는 퍼센트 인코딩한다 (변환기가 풀어서 찾는다).

## 공개 API (`md2hwpx.diagram`)

```python
class DiagramError(Exception): ...

@dataclass(frozen=True)
class DiagramBlock:
    lang: str    # "mermaid" | "plantuml"
    code: str    # 펜스를 제외한 본문
    start: int   # 여는 펜스 줄 인덱스 (0부터)
    end: int     # 닫는 펜스 줄 인덱스 (포함)
    prefix: str  # 여는 펜스 줄에서 펜스 앞의 글자 (기본 "")

def find_diagram_blocks(markdown: str) -> list[DiagramBlock]
def render_mermaid(code: str, out_path: Path) -> None
def render_plantuml(code: str, out_path: Path) -> None
def render_diagrams(markdown: str, out_dir: Path, link_base: Path | None = None) -> str
```

- `render_*` 는 도구가 0이 아닌 코드로 끝나거나 PNG 를 만들지 못하면 `DiagramError` 를 발생시킨다.
  메시지에는 도구의 stderr 를 포함한다.
- 다이어그램 하나의 제한 시간은 60 초(`DIAGRAM_TIMEOUT`)다. 넘으면 도구를 끝내고
  `DiagramError("<도구> timed out after 60 s")` 를 발생시킨다. 도구는 새 프로세스 그룹에서 실행하고 그룹째 끝낸다:
  `mmdc` 가 띄운 Chromium 이 남으면 출력 파이프가 열려 있어 기다림이 끝나지 않는다.
- `render_diagrams` 는 치환된 Markdown 문자열을 반환한다. 다이어그램이 없으면 입력을 그대로 반환한다.

## 검증 기준

| 항목 | 방법 |
|------|------|
| 블록 감지 (백틱/물결, 들여쓰기, 긴 펜스, 미종료, 중첩, 목록·인용문 안) | 단위 테스트, 외부 도구 불필요 |
| 목록·인용문 안 치환 | 렌더러를 가짜로 바꿔 접두어(들여쓰기, `> `)가 유지되는지 확인, 외부 도구 불필요 |
| mermaid PNG 생성 | `mmdc` 있을 때만 실행, PNG 시그니처 확인 |
| plantuml PNG 생성 | `plantuml` 있을 때만 실행, PNG 시그니처 확인 |
| 문법 오류 시 `DiagramError` | 각 도구로 잘못된 코드 렌더링 |
| 제한 시간 | 멈추는 가짜 도구(자식 프로세스 포함)로 `DiagramError`, 기다림이 제한 시간 근처에서 끝나고 자식도 끝남 |
| 치환 결과 | 이미지 링크 줄로 바뀌고 나머지 본문은 유지 |
| 앞뒤 블록 유지 | 가짜 렌더러로, 바로 뒤의 `---`·`===`·들여쓴 줄과 바로 앞의 표·목록 항목·인용문이 치환 뒤에도 같은 블록인지 확인 |
| 파일명과 중복 렌더링 | 가짜 렌더러로, 링크가 `<언어>-<SHA-256 앞 12자리>.png` 이고 같은 코드는 한 번만 렌더링하는지 확인 |
| 공백이 든 폴더의 링크 | 가짜 렌더러로, 치환한 링크를 파서가 이미지로 읽고 그 파일을 가리키는지 확인 |
