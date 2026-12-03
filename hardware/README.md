# HW 연동 — 카메라 1대, 9시점 (프로토콜 v3)

기존 OCR, SQLite, ONNX, EAS 및 의존성은 유지한다. Firebase REST API와 Spark, rclone/Google Drive를 사용한다. AI 자동 분석과 푸시 알림은 범위 밖이다.

## 실행
- Firebase 이메일/비밀번호 테스트 계정 및 실제 UID로 제한한 Firestore 규칙을 콘솔에 게시한다. 단일 테스트 계정용이며 운영 권한 분리는 미구현이다. 비밀번호, 토큰, OAuth 설정은 커밋하지 않는다.
- Pi에서 fswebcam, rclone 및 gdrive remote 인증을 준비한다. `fridge_remote_capture.py`와 `fridge_session_capture.py`를 같은 폴더에 둔다.
- Pi: `python3 fridge_session_capture.py worker` (기본 카메라 경로는 코드 참조, 필요 시 `--camera /dev/video0`). 인증 입력 후 READY 확인.
- 노트북: `python hardware/pi/fridge_session_capture.py send` (터미널 시험용). 기존 세션은 `send --session ID`로 재개한다. 앱 세션에는 사용하지 않는다.
- 앱: 품목 상세 → 잔여량 측정 시작 → HW 계정 로그인 → T0/T1/T2 → 새 세션. 위쪽 0° 촬영, 카메라를 측면으로 이동하여 고정, 측면 0°부터 315°까지 45°씩 회전. 각 업로드 성공 후 다음 버튼 활성화.
- 종료: 작업 완료 후 Pi에서 Ctrl+C. 시험 중만 실행하여 무료 읽기 한도를 관리한다. 세션 화면 닫기는 서버 작업 취소가 아니다. 중단/실패 시 Firestore와 Drive를 확인하고 실패 세션은 새로 시작한다. 강제 종료 자동 복구 및 장치 예약 미구현. 한 장치/한 시험 세션만 사용.

## 프로토콜 v3
- capture_sessions/{id}: owner_uid, device_id=fridge_01, item_id, item_name, mode, step(0~9), image_count=step, status, error, protocol_version=3. command_id는 명령 전송 시 추가.
- capture_commands/{id}_{step}: owner_uid, device_id, session_id, step(0~8), angle(0,0,45,...315), views(단일 view 문자열), status, protocol_version=3. 명령 생성과 세션 pending 변경은 조건부 원자적 commit.
- Worker는 v3만 처리하며 pending → capturing → uploading → completed(명령), 세션은 step/count 증가 후 waiting_angle 또는 ready_for_inference(9장). 실패 시 step/count 유지. 구형 v1 세션은 앱에서 거부한다. v2 단일 사진 시험은 기존 별도 Worker로만 실행한다.
- Drive: smart_fridge_captures/sessions/{id}/{id}_top.jpg, {id}_side_000.jpg ... {id}_side_315.jpg. 9장 완료는 AI 분석 완료가 아니다. 앱은 전경에서 작업 중 5초 간격 조회, 완료 후 자동 조회 중지. T0/T1/T2는 실험 태그이며 잔여량 자동 갱신 없음.

## 검증
- 사용자 실장비 시험: v2 반복 원격 촬영/업로드 성공, v3 단일 카메라 9장 Drive 업로드 및 Firebase 완료 확인.
- 앱 v3 순수 TS 및 모의 통신 테스트: `tsc --strict --target ES2022 --module commonjs --lib ES2022,DOM --outDir /tmp/fridge-ts src/services/hardware/firebase.ts src/services/hardware/capture.ts` 후 `node hardware/tests/protocol.cjs /tmp/fridge-ts` (Git Bash 환경에 맞게 출력 경로 조정).
- 전체 RN typecheck/lint, APK 및 실제 모바일 앱 연동은 아직 미검증. 기존 ONNX 모델 및 빌드 권한 확보 후 검증한다.
