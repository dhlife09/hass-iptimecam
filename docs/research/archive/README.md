# ipTIME CAM 분석 자료실

앱 1.78, 펌웨어 1.094의 정적 분석과 펌웨어 1.092 장비에서의 관찰 기록이다. 날짜가 붙은 보고서는 당시 가설과 실패한 실험도 포함한다. 현재 사용법은 [통합 설명서](../../../README.md), 최종 지원 범위는 [검증 문서](../../validation.md)를 먼저 확인한다.

## 주제별 자료

| 주제 | 자료와 읽는 순서 |
| --- | --- |
| 앱 구조와 통신 | [초기 설계](IMPLEMENTATION-PLAN.txt), [APK 목록 분석](inventory/FINDINGS.md), [클래스와 메서드](inventory/focused-class-inventory.json) |
| 기종 비교 | [펌웨어 분석](firmware/ANALYSIS.txt), [웹 동작 비교](firmware/comparison/FINDINGS.txt), [파일 차이](firmware/comparison/inventory-diff.json) |
| 설치와 검색 | [QR 표시와 검색 흐름](onboarding/FINDINGS.txt), [기기 등록 절차](../../discovery.md) |
| PTZ | [모델별 기능 판단](model-ptz/FINDINGS.md), [좌표 저장과 이동](preset-protocol-20261201/FINDINGS.md), [방향 이동 실측](live-validation-20261201/direction-live.json) |
| 움직임 | [이벤트 기록 형식](motion/static-motion-evidence.txt), [센서 검증](motion/README.md) |
| 음성 송신 | [초기 설계](AUDIO-LOCAL-DESIGN.txt), [녹음 형식](speaker-debug-20261201/apk-voice-findings.md), [multipart 전송 비교](speaker-debug-20261201/firmware-framing-findings.md) |
| 음성 수신 | [앱 처리](audio-startup-20261201/apk-mic-findings.md), [펌웨어와 RTSP](audio-startup-20261201/firmware-mic-findings.md), [음소거 전환](mic-no-sound-20261202/findings.md) |
| 재생 품질 | [시작 지연](video-startup-20261201/findings.md), [끊김 관찰](audio-stutter-20261202/findings.md), [세그먼트 시각](../c200e-track-timing.json) |
| 장비 확인 | [실기기 확인 순서](live-validation-20261201/README.md), [프리셋과 마이크 관찰](preset-mic-check-20261202/live-state.json) |

## REA 근거 찾기

[rea-index.json](rea-index.json)의 `sources`는 당시 분석 산출물 25개에 포함된 224개 기록의 근거 ID를 담는다. `records`에는 중복을 제거한 163개 기록을 저장했다. 보고서의 `ev_`로 시작하는 ID를 검색하면 분석 작업, 클래스, 메서드 서명, 상위 기록 등을 확인할 수 있다. 다음 명령은 저장소 루트에서 실행한다.

```sh
python -c "import json,pathlib; d=json.loads(pathlib.Path('docs/research/archive/rea-index.json').read_text(encoding='utf-8')); print(*[(k,v.get('signature')) for k,v in d['records'].items() if v.get('method_name')=='getQuery'],sep=chr(10))"
```

`result_sha256`은 REA의 normalized_result를 Python에서 키 정렬, UTF-8, 공백 없는 JSON 구분자로 직렬화한 값의 SHA-256이다. 원본 도구 출력과 비교할 때 쓴다. 덤프 전체나 디컴파일 본문은 이 색인에서 복원할 수 없다. 과거 보고서의 파일명은 일부가 원시 산출물을 가리킨다.

## 재현 범위

원본 파일 식별에는 [artifacts.json](artifacts.json)을 사용한다. 앱 배포자의 서명 검증 결과는 포함하지 않는다. 펌웨어 배포처는 [출처 목록](firmware/ANALYSIS.txt)에 있다. 앱·펌웨어 바이너리, 원시 문자열 표, 디컴파일 코드, 제삼자 소스 사본, 개인 대시보드, 네트워크 구성, 인증값, 화면과 녹음은 배포하지 않는다. 실측 JSON에서 기기 식별자와 위치 등은 삭제하거나 대체했다.

- 합성 음성 실험은 Python 3.12와 FFmpeg, ffprobe가 있는 환경에서 아래 명령으로 실행한다. 패킷 검사는 로컬 가상 서버와 예시 계정을 사용한다. PCMU 실험은 합성음 MP3와 결과 JSON을 만든다. 실제 카메라 접속 없이 실행할 수 있다.
- APK 분석을 다시 할 때는 별도 작업 공간에서 기본 APK와 ARMv7 분할 APK를 `input/`에 두고 `inventory/inventory.py`와 `inventory/class_inventory.py`를 사용한다.
- 펌웨어 비교는 동일한 원본을 `firmware/`에 두고 `inspect_images.py`, `extract_squashfs.py`, `comparison/compare.py` 순으로 진행한다. 추출에는 dissect.squashfs가 필요하다. 원본 없이도 보관된 두 rootfs 목록의 일반 파일 경로와 해시를 대조할 수 있다.
- 분석 스크립트 중 일부는 같은 이름의 결과 파일을 다시 쓴다. 원본과 새 덤프가 커밋에 섞이지 않도록 작업 후 변경 목록을 확인한다.

```sh
python docs/research/archive/audio-startup-20261201/packet_probe_fixture.py
python docs/research/archive/audio-qa/rtsp_audio_check.py
```
