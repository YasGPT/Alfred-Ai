import React, {useEffect, useRef} from 'react';
import {Animated, StyleSheet, View} from 'react-native';
import {DARK_THEME, ThemeColors} from '../theme';

export function TypingDots({colors = DARK_THEME}: {colors?: ThemeColors}) {
  const a1 = useRef(new Animated.Value(0.3)).current;
  const a2 = useRef(new Animated.Value(0.3)).current;
  const a3 = useRef(new Animated.Value(0.3)).current;

  useEffect(() => {
    const pulse = (val: Animated.Value, delay: number) =>
      Animated.loop(
        Animated.sequence([
          Animated.delay(delay),
          Animated.timing(val, {
            toValue: 1,
            duration: 320,
            useNativeDriver: true,
          }),
          Animated.timing(val, {
            toValue: 0.3,
            duration: 320,
            useNativeDriver: true,
          }),
          Animated.delay(320 - Math.min(delay, 320)),
        ]),
      );

    const anim = Animated.parallel([
      pulse(a1, 0),
      pulse(a2, 140),
      pulse(a3, 280),
    ]);
    anim.start();
    return () => anim.stop();
  }, [a1, a2, a3]);

  return (
    <View style={styles.row} accessibilityLabel="Alfred is thinking">
      <Animated.View style={[styles.dot, {backgroundColor: colors.textPrimary, opacity: a1}]} />
      <Animated.View style={[styles.dot, {backgroundColor: colors.textPrimary, opacity: a2}]} />
      <Animated.View style={[styles.dot, {backgroundColor: colors.textPrimary, opacity: a3}]} />
    </View>
  );
}

const styles = StyleSheet.create({
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingVertical: 4,
    paddingHorizontal: 2,
  },
  dot: {
    width: 7,
    height: 7,
    borderRadius: 3.5,
  },
});
