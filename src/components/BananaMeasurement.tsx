import React, { useCallback, useRef, useState } from 'react';
import { AppState, Pressable, Text, View } from 'react-native';
import { useFocusEffect } from 'expo-router';
import { colors, spacing } from '@/constants/theme';
import { readBananaMeasurement, requestBananaPairCode } from '@/services/feedback/local';

interface Props {
  itemId: string;
  fruitCount: number;
  save: (id: string, quantity: number, measurement: { id: string; parts: number[] }) => void;
}

export function BananaMeasurement({ itemId, fruitCount, save }: Props) {
  const [code, setCode] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const [connected, setConnected] = useState(false);
  const [waiting, setWaiting] = useState(false);
  const [pairError, setPairError] = useState('');
  const pairing = useRef(false);
  const generation = useRef(0);

  useFocusEffect(useCallback(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      const started = generation.current;
      if (!pairing.current && AppState.currentState === 'active') {
        try {
          const result = await readBananaMeasurement(itemId);
          if (active && started === generation.current && !pairing.current) {
            setConnected(result !== undefined);
            setWaiting(result?.paired === true && result.measurement === null);
            setProblem('');
            const value = result?.measurement;
            if (value && typeof value === 'object' && 'id' in value && 'parts' in value && typeof value.id === 'string' &&
                Array.isArray(value.parts) && value.parts.length === fruitCount &&
                value.parts.every(part => typeof part === 'number' && Number.isFinite(part) && part >= 0 && part <= 1)) {
              const parts: number[] = value.parts;
              save(itemId, parts.reduce((total, part) => total + part, 0), { id: value.id, parts });
            }
          }
        } catch {
          if (active && started === generation.current) setProblem('측정 결과에 연결할 수 없어요.');
        }
      }
      if (active) timer = setTimeout(poll, 3000);
    }
    void poll();
    return () => { active = false; clearTimeout(timer); };
  }, [itemId, fruitCount, save]));

  async function pair() {
    if (pairing.current) return;
    pairing.current = true;
    generation.current += 1;
    setBusy(true);
    setPairError('');
    try {
      setCode(await requestBananaPairCode(itemId, fruitCount));
      setWaiting(true);
    } catch (error) {
      setPairError(error instanceof Error ? error.message : '측정 연결에 실패했어요.');
    } finally {
      pairing.current = false;
      setBusy(false);
    }
  }

  return (
    <View style={{ marginTop: spacing.md, gap: spacing.xs }}>
      <Pressable accessibilityRole="button" disabled={busy} onPress={pair}>
        <Text style={{ color: colors.accent }}>{busy ? '연결 중…' : code ? '새 측정 연결 코드 만들기' : '냉장고 잔여량 연동 버튼'}</Text>
      </Pressable>
      {code && <Text selectable style={{ color: colors.textPrimary }}>{code}</Text>}
      <Text style={{ color: colors.textMuted }}>
        {pairError || problem || (waiting ? '측정 결과를 기다리는 중이에요.' : connected ? '새 측정 결과가 자동으로 반영돼요.' : '자동 측정을 사용하려면 서버를 연결해 주세요.')}
      </Text>
    </View>
  );
}
