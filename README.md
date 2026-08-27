# 짱구는 못말려: 시네마랜드 대모험 (GBA) 한국어 패치

<p align="center">
  <img src="images/glyph_drop_before_after.png" width="620" alt="글자 누락 버그 수정 전/후">
</p>

GBA용 『Shin chan - Aventuras en Cineland』(스페인어판)을 원문으로 삼아 만든
**비공식 한국어 팬 번역 패치**입니다. [LeonarthCG의 영문 번역](https://github.com/LeonarthCG/Shin-chan-Translation)
을 토대로, 대사 전체를 한국어로 옮기고 8×16 가변폭 한글 확장 폰트를 새로 주입했습니다.

번역 데이터·폰트 생성기·이벤트 스크립트까지 **패치를 처음부터 다시 만들 수 있는 일체**가 들어 있습니다.

> **롬 파일은 포함되어 있지 않습니다.** 본인이 소유한 정품 롬이 필요합니다.

---

## 빠른 시작

**그냥 한글로 플레이하고 싶다면** — [Releases](../../releases) 에서
`Shin-chan-Cineland-Korean.xdelta` 를 받아 원본 롬에 적용하세요.

```
xdelta3 -d -s "Shin chan - Aventuras en Cineland (Spain).gba" Shin-chan-Cineland-Korean.xdelta "Shin-chan Cineland (Korean).gba"
```

UPS(`patch/Shin-chan-Cineland-Korean.ups`), BPS(`patch/Shin-chan-Cineland-Korean.bps`) 패치도
함께 들어 있습니다 — [Flips](https://github.com/Alcaro/Flips) 등 원하는 패처를 쓰셔도 됩니다.

**직접 빌드하고 싶다면**:

1. [Event Assembler](http://feuniverse.us/t/event-assembler/1749) 를 받아 `Event Assembler/` 폴더에 압축을 풉니다.
2. [ups](https://github.com/rameshvarun/ups/releases) 를 받아 `ups/` 폴더에 압축을 풉니다.
3. 스페인어판 원본 롬을 `Text/rom_clean.gba` 로 넣습니다.

```
cd Text
python korean_font.py   # 한글 폰트 생성
python parser.py        # 번역 텍스트 → 이벤트 스크립트
cd ..
copy Text\rom_clean.gba rom_translated.gba
"Event Assembler\ColorzCore.exe" A FE8 -output:rom_translated.gba -input:"ROM Buildfile.event"
python Text\verify_korean_gates.py   # 인코딩/포인터 무결성 검증
```

| 항목 | 값 |
|---|---|
| 원본 MD5 | `0dbc85a954aba764a3bbae2e078d26f0` |
| 패치본 MD5 | `4349f034f17abc99051ffde3806e4b13` |
| 원본 크기 | 16,777,216 바이트 |
| 패치본 크기 | 17,366,160 바이트 (한글 폰트/텍스트 확장 공간 추가) |

---

## 패치 내용

- 인트로 컷씬, 메인 스토리 대사, NPC 대사, 아이템 획득 메시지 전체 한국어화
- 8×16 가변폭 한글 폰트 763자 + 라틴 별칭 확장 주입 (`Text/korean_font.py`)
- 메뉴 텍스트 일부(가족/슈트 선택 등) 한글화

### 발견하고 고친 버그: 특정 글자가 화면에서 통째로 사라짐

번역 도중 특정 글자(`접`, `즐`, `겼` 등)가 대사창에서 **조용히 사라지는** 문제를 발견했습니다.
ROM 인코딩·폰트 데이터는 전부 정상인데, 실제 화면에는 안 그려지는 이상한 증상이었습니다.

라이브 디버깅(Mesen2 브레이크포인트 + Lua 트레이스)으로 원인을 추적한 결과:

> 원작(스페인어판) 텍스트 엔진이 16비트 대사 워드의 특정 비트 패턴
> (`word & 0xE00 == 0x200`)을 "제어/압축 코드"로 오인해서 그리기를 건너뜁니다.
> 한글 확장 글자는 `0x4000 | (0x80 + 글자순번)` 형식으로 인코딩되는데,
> **글자 순번이 384~895 범위에 들어가면** 이 조건에 우연히 걸립니다.
> 당시 사용 중이던 763개 한글 글자 중 **379개(약 절반)** 가 이 위험 구간에 있었습니다.

`Text/korean_font.py` 의 글자 순번 배정 로직에 384번째 자리마다 미사용 플레이스홀더
512개를 끼워 넣어, 실제 글자가 위험 구간을 건너뛰고 안전한 위치로 밀리도록 고쳤습니다.
게임 코드(ASM)는 전혀 건드리지 않았고, 앞으로 번역이 추가되어도 자동으로 안전합니다.

자세한 조사 과정과 디버깅 노하우는 [`docs/devlog.md`](docs/devlog.md) 에 남겨 두었습니다.

---

## 저장소 구성

```
Text/
  Translation/         번역 원문 (여기를 고치면 됩니다)
  Parsed/               parser.py 가 생성하는 중간 이벤트 스크립트
  korean_font.py         한글 폰트 생성 (버그 수정 포함)
  parser.py               번역문 → 게임 텍스트 인코딩
  verify_korean_gates.py  ROM 인코딩·포인터 무결성 검증
  korean_glyphs.txt       생성된 글자 순번표 (자동 생성 파일)

Graphics/               타이틀 로고 등 이미지 리소스

patch/                  배포용 패치 (ups / bps / xdelta)
docs/devlog.md           개발 일지 — 버그 조사 전체 과정
images/                 README 용 샘플 이미지
```

---

## 검증

- `Text/verify_korean_gates.py` — Translation 원문 → 실제 ROM 워드 스트림을
  게임과 동일한 인코딩 규칙으로 전수 대조 (포인터 정합성, 종결자, 문자열 겹침 등 5개 게이트)
- 위에서 설명한 글자 누락 버그는 에뮬레이터 실기 테스트로 재현 → 수정 → 재확인까지
  거쳤습니다 (`docs/devlog.md` 참고)

---

## 알려진 제한

- 메뉴 화면 일부 텍스트는 영문 그래픽 그대로입니다 (별도 이미지 리소스라 폰트 교체만으로는 해결되지 않음).
- 이 저장소는 [LeonarthCG/Shin-chan-Translation](https://github.com/LeonarthCG/Shin-chan-Translation)
  (영문 번역)을 기반으로 하며, 영문판에 남아있던 의역/해석 그대로 옮긴 부분이 있을 수 있습니다.

---

## 라이선스와 출처

- 이 저장소의 도구·스크립트·번역 데이터는 원 저장소([LeonarthCG](https://github.com/LeonarthCG/Shin-chan-Translation))의
  라이선스를 따릅니다.
- 게임 원본 텍스트·데이터·이미지의 저작권은 원 제작사에 있습니다. 본 저장소는 롬을 포함하지 않습니다.
- 이 패치는 비공식 팬 번역이며, 원 개발사/배급사와 무관합니다. 정품 롬 소유자 본인의 사용만을 전제로 합니다.

## 기여

번역 오류나 화면 표시 문제를 발견하시면 이슈로 알려주세요. 어느 대사인지(가능하면 스크린샷과
함께) 남겨 주시면 확인이 빠릅니다.
