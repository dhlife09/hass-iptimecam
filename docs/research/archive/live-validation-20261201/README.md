# 2026-12-01 실기기 검증 순서

Home Assistant 2026.9.4와 두 카메라의 1.092 펌웨어에서 진행한 실험이다. 각 파일은 한 시점의 결과만 보여 준다.

1. C200E 등록 후 HA 재시작과 영상 재생을 확인했다. 고정 카드의 카메라 선택과 제어 대상이 일치하는지 다시 확인했다. [제어와 복원](c200e-controls.json)
2. 같은 LAN에서 두 모델을 모두 발견했다. 시험 데이터로 만든 QR의 표시와 입력값 정리를 확인했다. 초기 설정 대기 중인 기기가 없어 카메라가 QR을 읽는 단계는 검증하지 못했다. [등록 가능 여부](qr-field-test-availability.json)
3. C200은 [프레임 디코딩](c200-frame-result.json)과 [스냅샷](c200-ha-snapshot.json)을 확인했다. 좌표 요청 성공, 실제 이동, 복귀는 별도로 판정했다. [중앙 이동](center-completion.json) · [프리셋 허용 오차](native-preset-live.json)
4. C200에서 [오디오 채널 협상](c200-audio-packets.json)과 패킷 도착이 일치하지 않았다. [재시작 직후 기록](c200-after-reboot.json)에는 초기 시간 초과와 안정화 뒤 패킷 수신이 함께 있다. 이후 [HA 재생 검사](c200-ha-audio-after-reboot.json)에서 재생 시간이 증가했고 마이크를 복원했다.
5. 음성 전송 요청의 응답과 실제 재생을 구분했다. [브라우저 합성 입력](browser-worklet-result.json)으로 변환을 점검했고, 실제 발화가 두 스피커 모두에서 들렸다는 [현장 확인](user-speech-confirmation.json)을 별도로 기록했다.
6. 당시 영상 시작 실험은 미리 로딩과 제어 카드의 중복 플레이어 제거를 함께 다뤘다. 이후 적용한 [현재 프리뷰 정책](../../../playback.md)은 유휴 부하를 낮추기 위해 미리 로딩을 끄는 방식이다.
