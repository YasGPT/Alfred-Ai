import React, {useEffect, useRef} from 'react';
import {
  Animated,
  Modal,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {ThemeColors} from '../theme';
import {AlfredLogo, CloseXIcon, MicIcon} from './Icons';

export type VoiceCallPhase = 'listening' | 'thinking' | 'speaking' | 'paused';

interface Props {
  visible: boolean;
  colors: ThemeColors;
  phase: VoiceCallPhase;
  muted: boolean;
  partialTranscript: string;
  lastUserLine: string;
  lastReplyLine: string;
  statusNote: string;
  onToggleMute: () => void;
  onInterruptOrSpeak: () => void;
  onEndCall: () => void;
}

/**
 * Fullscreen ChatGPT-style monochrome Live Voice Call interface.
 * Loops Listening -> Thinking -> Speaking -> Listening cleanly until
 * the user hangs up or says "Alfred quit now".
 */
export function VoiceCallOverlay({
  visible,
  colors,
  phase,
  muted,
  partialTranscript,
  lastUserLine,
  lastReplyLine,
  statusNote,
  onToggleMute,
  onInterruptOrSpeak,
  onEndCall,
}: Props) {
  const insets = useSafeAreaInsets();
  const pulseScale = useRef(new Animated.Value(1)).current;
  const ringOpacity = useRef(new Animated.Value(0.25)).current;

  useEffect(() => {
    if (!visible) return;
    if (phase === 'paused' || muted) {
      pulseScale.setValue(1);
      ringOpacity.setValue(0.15);
      return;
    }

    const highScale = phase === 'speaking' ? 1.18 : phase === 'listening' ? 1.11 : 1.05;
    const duration = phase === 'speaking' ? 520 : phase === 'thinking' ? 750 : 880;
    const anim = Animated.loop(
      Animated.sequence([
        Animated.parallel([
          Animated.timing(pulseScale, {
            toValue: highScale,
            duration,
            useNativeDriver: true,
          }),
          Animated.timing(ringOpacity, {
            toValue: 0.65,
            duration,
            useNativeDriver: true,
          }),
        ]),
        Animated.parallel([
          Animated.timing(pulseScale, {
            toValue: 1,
            duration,
            useNativeDriver: true,
          }),
          Animated.timing(ringOpacity, {
            toValue: 0.2,
            duration,
            useNativeDriver: true,
          }),
        ]),
      ]),
    );
    anim.start();
    return () => anim.stop();
  }, [visible, phase, muted, pulseScale, ringOpacity]);

  const phaseLabel = muted
    ? 'Microphone muted'
    : phase === 'listening'
      ? 'Listening...'
      : phase === 'thinking'
        ? 'Thinking...'
        : phase === 'speaking'
          ? 'Speaking — tap orb to interrupt'
          : 'Paused — tap orb to talk';

  const captionText =
    phase === 'listening' && partialTranscript
      ? `"${partialTranscript}"`
      : phase === 'speaking' && lastReplyLine
        ? lastReplyLine
        : phase === 'thinking' && lastUserLine
          ? `"${lastUserLine}"`
          : lastReplyLine || 'Talk naturally like a friend. Say "Alfred quit now" anytime to exit.';

  return (
    <Modal visible={visible} animationType="fade" onRequestClose={onEndCall}>
      <View
        style={[
          styles.container,
          {
            backgroundColor: colors.bg,
            paddingTop: Math.max(insets.top + 10, 22),
            paddingBottom: Math.max(insets.bottom + 18, 28),
          },
        ]}>
        <View style={styles.topBar}>
          <View style={styles.brandRow}>
            <View
              style={[
                styles.liveDot,
                {
                  backgroundColor: muted ? colors.textMuted : colors.textPrimary,
                },
              ]}
            />
            <Text style={[styles.topTitle, {color: colors.textPrimary}]}>
              Alfred Voice
            </Text>
          </View>
          <Text style={[styles.topHint, {color: colors.textSecondary}]}>
            Live Call
          </Text>
        </View>

        <View style={styles.centerStage}>
          <Pressable onPress={onInterruptOrSpeak} style={styles.orbTouch}>
            <Animated.View
              style={[
                styles.outerRing,
                {
                  borderColor: colors.textPrimary,
                  opacity: ringOpacity,
                  transform: [{scale: pulseScale}],
                },
              ]}
            />
            <Animated.View
              style={[
                styles.innerOrb,
                {
                  backgroundColor: colors.cardElevated,
                  borderColor: colors.borderStrong,
                  transform: [{scale: phase === 'speaking' ? pulseScale : 1}],
                },
              ]}>
              <AlfredLogo size={108} borderColor={colors.borderStrong} />
            </Animated.View>
          </Pressable>

          <Text style={[styles.phaseTitle, {color: colors.textPrimary}]}>
            {phaseLabel}
          </Text>

          {statusNote ? (
            <Text style={[styles.statusNote, {color: colors.error}]}>
              {statusNote}
            </Text>
          ) : null}

          <View
            style={[
              styles.captionBox,
              {backgroundColor: colors.surface, borderColor: colors.border},
            ]}>
            <Text
              selectable
              style={[styles.captionText, {color: colors.textSecondary}]}
              numberOfLines={4}>
              {captionText}
            </Text>
          </View>
        </View>

        <View style={styles.controlsBar}>
          <View style={styles.controlItem}>
            <Pressable
              onPress={onToggleMute}
              style={[
                styles.roundCtrlBtn,
                {
                  backgroundColor: muted ? colors.accent : colors.cardElevated,
                  borderColor: colors.borderStrong,
                },
              ]}
              accessibilityLabel={muted ? 'Unmute microphone' : 'Mute microphone'}>
              <MicIcon
                size={24}
                color={muted ? colors.accentText : colors.textPrimary}
                muted={muted}
              />
            </Pressable>
            <Text style={[styles.ctrlLabel, {color: colors.textSecondary}]}>
              {muted ? 'Unmute' : 'Mute'}
            </Text>
          </View>

          <View style={styles.controlItem}>
            <Pressable
              onPress={onEndCall}
              style={[styles.roundCtrlBtn, styles.endCallBtn, {backgroundColor: colors.dangerSolid}]}
              accessibilityLabel="End voice call">
              <CloseXIcon size={22} color="#FFFFFF" />
            </Pressable>
            <Text style={[styles.ctrlLabel, {color: colors.textSecondary}]}>
              End
            </Text>
          </View>
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    paddingHorizontal: 22,
    justifyContent: 'space-between',
  },
  topBar: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  brandRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  liveDot: {
    width: 8,
    height: 8,
    borderRadius: 4,
  },
  topTitle: {
    fontSize: 17,
    fontWeight: '600',
    fontFamily: 'serif',
  },
  topHint: {
    fontSize: 12,
    letterSpacing: 0.8,
    textTransform: 'uppercase',
  },
  centerStage: {
    alignItems: 'center',
    justifyContent: 'center',
    gap: 22,
  },
  orbTouch: {
    width: 210,
    height: 210,
    alignItems: 'center',
    justifyContent: 'center',
  },
  outerRing: {
    position: 'absolute',
    width: 196,
    height: 196,
    borderRadius: 98,
    borderWidth: 1.5,
  },
  innerOrb: {
    width: 146,
    height: 146,
    borderRadius: 73,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  phaseTitle: {
    fontSize: 19,
    fontWeight: '600',
    textAlign: 'center',
  },
  statusNote: {
    fontSize: 13,
    textAlign: 'center',
    paddingHorizontal: 14,
  },
  captionBox: {
    width: '100%',
    borderRadius: 16,
    borderWidth: 1,
    paddingVertical: 14,
    paddingHorizontal: 16,
    minHeight: 74,
    justifyContent: 'center',
  },
  captionText: {
    fontSize: 14.5,
    lineHeight: 21,
    textAlign: 'center',
  },
  controlsBar: {
    flexDirection: 'row',
    justifyContent: 'space-evenly',
    alignItems: 'center',
    paddingHorizontal: 20,
  },
  controlItem: {
    alignItems: 'center',
    gap: 8,
  },
  roundCtrlBtn: {
    width: 64,
    height: 64,
    borderRadius: 32,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  endCallBtn: {
    borderWidth: 0,
  },
  ctrlLabel: {
    fontSize: 12.5,
    fontWeight: '500',
  },
});
