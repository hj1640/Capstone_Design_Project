import React, { useEffect, useRef, useState } from 'react';
import { AppState, Button, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { useLocalSearchParams } from 'expo-router';
import { randomUUID } from 'expo-crypto';
import { useFridge } from '@/context/FridgeContext';
import { signIn, type Auth } from '@/services/hardware/firebase';
import { angleForStep, VIEWS, createSession, readSession, requestCapture, type Session } from '@/services/hardware/capture';
import { colors } from '@/constants/theme';

// 12/3 UX 단순화: 통신·프로토콜 로직은 그대로, 화면만 "지금 할 일 1개 + 버튼 1개"로 정리
// - 촬영 상태(T0/T1/T2)를 누르면 바로 세션 시작
// - 세션 ID·복구·로그아웃은 "고급" 안으로
// - 9장 업로드 후에도 Colab 분석(processing/completed)까지 자동 조회
const WAITING = ['pending', 'capturing', 'uploading', 'ready_for_inference', 'processing'];
const STATUS_KO: Record<string, string> = {
  waiting_angle: '촬영 대기', pending: '촬영 요청 보냄', capturing: '찍는 중', uploading: 'Drive에 올리는 중',
  ready_for_inference: '9장 완료 · 분석 대기', processing: 'AI 분석 중', completed: '분석 완료', failed: '실패',
};
const MODES: { key: Session['mode']; label: string }[] = [
  { key: 'T0', label: 'T0 처음 (통째)' },
  { key: 'T1', label: 'T1 1차 자른 후' },
  { key: 'T2', label: 'T2 2차 자른 후' },
];

export default function HardwareCaptureScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { fridgeItems } = useFridge();
  const item = fridgeItems.find(i => i.id === id);
  const [email, setEmail] = useState('fridge-test@example.com');
  const [password, setPassword] = useState('');
  const [auth, setAuth] = useState<Auth | null>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [sessionId, setSessionId] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [advanced, setAdvanced] = useState(false);
  const [active, setActive] = useState(AppState.currentState === 'active');
  const lock = useRef(false);
  useEffect(() => { const sub = AppState.addEventListener('change', s => setActive(s === 'active')); return () => sub.remove(); }, []);
  async function run(fn: () => Promise<void>) {
    if (lock.current) return; lock.current = true; setBusy(true); setError('');
    try { await fn(); } catch (e) { setError(e instanceof Error ? e.message : '통신 실패'); } finally { lock.current = false; setBusy(false); }
  }
  useEffect(() => {
    if (!auth || !session || !active || !id || !WAITING.includes(session.status)) return;
    let disposed = false; let inFlight = false;
    const timer = setInterval(async () => {
      if (disposed || inFlight || lock.current) return;
      inFlight = true;
      try { const fresh = await readSession(auth, session.id, id); if (!disposed && !lock.current) { setSession(fresh); setError(''); } }
      catch (e) { if (!disposed) setError(e instanceof Error ? e.message : '상태 조회 실패'); }
      finally { inFlight = false; }
    }, 5000);
    return () => { disposed = true; clearInterval(timer); };
  }, [auth, session, active, id]);
  if (!item || !id) return <Text style={styles.text}>품목을 찾을 수 없습니다.</Text>;

  function startSession(mode: Session['mode']) {
    if (!auth || !item || !id) return;
    void run(async () => { const sid = randomUUID(); setSessionId(sid); setSession(await createSession(auth, sid, id, item.standardName, mode)); });
  }
  const step = session?.step ?? 0;
  const instruction = step === 0
    ? '카메라를 위쪽에 두고 회전판을 0°에 맞춰 주세요.'
    : step === 1
      ? '카메라를 옆으로 옮겨 고정하고, 회전판은 0° 그대로 두세요.'
      : `카메라는 그대로 두고 회전판을 ${angleForStep(step)}°로 돌려 주세요.`;

  return <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
    <Text style={styles.title}>{item.standardName} · 카메라로 잔여량 측정</Text>

    {!auth ? <View style={styles.card}>
      <Text style={styles.step}>1. 장치 계정 로그인</Text>
      <TextInput style={styles.input} autoCapitalize="none" keyboardType="email-address" value={email} onChangeText={setEmail} placeholder="이메일" />
      <TextInput style={styles.input} secureTextEntry value={password} onChangeText={setPassword} placeholder="비밀번호" />
      <Button title="로그인" disabled={busy || !email.trim() || !password} onPress={() => void run(async () => { try { setAuth(await signIn(email.trim(), password)); } finally { setPassword(''); } })} />
    </View> : !session ? <View style={styles.card}>
      <Text style={styles.step}>2. 지금 바나나 상태를 고르면 촬영이 시작돼요</Text>
      {MODES.map(m => <Button key={m.key} title={m.label} disabled={busy} onPress={() => startSession(m.key)} />)}
      <Text style={styles.muted}>처음 넣을 때 T0를 먼저 찍어야 잔여량을 계산할 수 있어요.</Text>
    </View> : <View style={styles.card}>
      <Text style={styles.big}>{session.imageCount} / 9장 · {session.mode}</Text>
      <Text style={styles.dots}>{VIEWS.map((_, i) => (i < session.imageCount ? '●' : '○')).join(' ')}</Text>
      <Text style={styles.text}>상태: {STATUS_KO[session.status] ?? session.status}</Text>

      {session.status === 'waiting_angle' && step < VIEWS.length && <>
        <Text style={styles.step}>{step === 0 ? '위쪽 사진' : `옆 ${angleForStep(step)}° 사진`}</Text>
        <Text style={styles.text}>{instruction} 움직임이 멈춘 뒤 눌러 주세요.</Text>
        <Button title={step === 0 ? '위쪽 촬영' : `${angleForStep(step)}° 촬영`} disabled={busy}
          onPress={() => void run(async () => { try { await requestCapture(auth, session); } finally { setSession(await readSession(auth, session.id, id)); } })} />
      </>}
      {['pending', 'capturing', 'uploading'].includes(session.status) && <Text style={styles.text}>라즈베리파이가 찍고 올리는 중이에요. 끝나면 다음 버튼이 나와요.</Text>}
      {['ready_for_inference', 'processing'].includes(session.status) && <Text style={styles.text}>9장 업로드 완료. AI가 부피를 계산하는 중이에요 (30초 정도).</Text>}
      {session.status === 'completed' && <>
        <Text style={styles.step}>분석 완료</Text>
        <Text style={styles.text}>품목 화면으로 돌아가면 남은 양이 바뀌어 있어요.</Text>
        <Button title="다음 측정 (다른 상태로)" onPress={() => { setSession(null); setSessionId(''); }} />
      </>}
      {session.status === 'failed' && <>
        <Text style={styles.error}>실패: {session.error || '장치 상태를 확인해 주세요.'}</Text>
        <Button title="처음부터 다시" onPress={() => { setSession(null); setSessionId(''); }} />
      </>}
    </View>}

    {busy && <Text style={styles.muted}>통신 중…</Text>}
    {!!error && <Text style={styles.error}>{error}</Text>}

    {!!auth && <>
      <Button title={advanced ? '고급 닫기' : '고급 (세션 복구 · 새로고침 · 로그아웃)'} onPress={() => setAdvanced(v => !v)} />
      {advanced && <View style={styles.card}>
        {session && <Text selectable style={styles.muted}>세션 ID: {session.id}</Text>}
        {session && <Button title="상태 새로고침" disabled={busy} onPress={() => void run(async () => setSession(await readSession(auth, session.id, id)))} />}
        {session && <Button title="세션 화면 닫기 (서버 작업 취소 아님)" disabled={busy} onPress={() => { setSession(null); setSessionId(''); }} />}
        {!session && <>
          <TextInput style={styles.input} autoCapitalize="none" value={sessionId} onChangeText={setSessionId} placeholder="복구할 촬영 세션 ID" />
          <Button title="세션 불러오기" disabled={busy || !sessionId.trim()} onPress={() => void run(async () => setSession(await readSession(auth, sessionId.trim(), id)))} />
        </>}
        <Button title="장치 계정 로그아웃" disabled={busy} onPress={() => { setAuth(null); setSession(null); setSessionId(''); setError(''); }} />
      </View>}
    </>}
  </ScrollView>;
}

const styles = StyleSheet.create({
  container: { padding: 16, gap: 12, backgroundColor: colors.background },
  card: { padding: 16, gap: 12, backgroundColor: colors.card, borderRadius: 12 },
  title: { fontSize: 18, fontWeight: '700', color: colors.textPrimary },
  step: { fontSize: 17, fontWeight: '700', color: colors.textPrimary },
  big: { fontSize: 28, fontWeight: '800', color: colors.textPrimary },
  dots: { fontSize: 20, letterSpacing: 2, color: colors.textPrimary },
  text: { fontSize: 15, color: colors.textPrimary },
  muted: { fontSize: 13, color: colors.textPrimary, opacity: 0.6 },
  input: { borderWidth: 1, borderColor: colors.border, borderRadius: 8, padding: 12, color: colors.textPrimary },
  error: { color: colors.statusDanger },
});
