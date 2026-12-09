import React, {useEffect, useRef} from 'react';
import {Animated, Image, StyleSheet, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';

const LOGO_IMG = require('../assets/alfred-logo.png');

export function SplashOverlay({onFinish}: {onFinish: () => void}) {
  const insets = useSafeAreaInsets();
  const logoScale = useRef(new Animated.Value(0.82)).current;
  const logoOpacity = useRef(new Animated.Value(0)).current;
  const ringScale = useRef(new Animated.Value(0.9)).current;
  const ringOpacity = useRef(new Animated.Value(0)).current;
  const textOpacity = useRef(new Animated.Value(0)).current;
  const overlayOpacity = useRef(new Animated.Value(1)).current;

  useEffect(() => {
    const anim = Animated.sequence([
      Animated.parallel([
        Animated.spring(logoScale, {
          toValue: 1,
          friction: 7,
          tension: 48,
          useNativeDriver: true,
        }),
        Animated.timing(logoOpacity, {
          toValue: 1,
          duration: 460,
          useNativeDriver: true,
        }),
        Animated.sequence([
          Animated.timing(ringOpacity, {
            toValue: 0.5,
            duration: 400,
            useNativeDriver: true,
          }),
          Animated.parallel([
            Animated.timing(ringScale, {
              toValue: 1.32,
              duration: 720,
              useNativeDriver: true,
            }),
            Animated.timing(ringOpacity, {
              toValue: 0,
              duration: 720,
              useNativeDriver: true,
            }),
          ]),
        ]),
        Animated.sequence([
          Animated.delay(200),
          Animated.timing(textOpacity, {
            toValue: 1,
            duration: 420,
            useNativeDriver: true,
          }),
        ]),
      ]),
      Animated.delay(520),
      Animated.timing(overlayOpacity, {
        toValue: 0,
        duration: 300,
        useNativeDriver: true,
      }),
    ]);

    anim.start(({finished}) => {
      if (finished) onFinish();
    });
    return () => anim.stop();
  }, [logoOpacity, logoScale, onFinish, overlayOpacity, ringOpacity, ringScale, textOpacity]);

  return (
    <Animated.View
      style={[
        styles.container,
        {
          opacity: overlayOpacity,
          paddingTop: insets.top,
          paddingBottom: Math.max(insets.bottom, 24),
        },
      ]}
      pointerEvents="auto">
      <View style={styles.center}>
        <View style={styles.logoStage}>
          <Animated.View
            style={[
              styles.pulseRing,
              {
                opacity: ringOpacity,
                transform: [{scale: ringScale}],
              },
            ]}
          />
          <Animated.View
            style={[
              styles.logoFrame,
              {
                opacity: logoOpacity,
                transform: [{scale: logoScale}],
              },
            ]}>
            <Image source={LOGO_IMG} style={styles.logoImg} resizeMode="cover" />
          </Animated.View>
        </View>

        <Animated.View style={{opacity: textOpacity, alignItems: 'center'}}>
          <Text style={styles.brand}>Alfred</Text>
          <Text style={styles.subtitle}>AI ASSISTANT</Text>
        </Animated.View>
      </View>

      <Animated.View style={[styles.footer, {opacity: textOpacity}]}>
        <Text style={styles.credit}>Designed by Yas</Text>
      </Animated.View>
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  container: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    backgroundColor: '#000000',
    justifyContent: 'space-between',
    alignItems: 'center',
    zIndex: 50,
  },
  center: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
  },
  logoStage: {
    width: 156,
    height: 156,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 22,
  },
  pulseRing: {
    position: 'absolute',
    width: 138,
    height: 138,
    borderRadius: 36,
    borderWidth: 1.5,
    borderColor: '#FFFFFF',
  },
  logoFrame: {
    width: 132,
    height: 132,
    borderRadius: 34,
    overflow: 'hidden',
    borderWidth: 1,
    borderColor: 'rgba(255, 255, 255, 0.18)',
  },
  logoImg: {
    width: '100%',
    height: '100%',
  },
  brand: {
    color: '#FFFFFF',
    fontSize: 38,
    fontFamily: 'serif',
    fontWeight: '600',
    letterSpacing: 0.4,
  },
  subtitle: {
    color: '#A3A3A3',
    fontSize: 12,
    letterSpacing: 3,
    marginTop: 6,
    fontWeight: '500',
  },
  footer: {
    paddingBottom: 14,
  },
  credit: {
    color: '#A3A3A3',
    fontSize: 13,
    letterSpacing: 1.4,
    fontWeight: '500',
  },
});
