import React, { useState } from 'react';
import {
  Modal,
  Pressable,
  ScrollView,
  Share,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { copyTextToClipboard } from '../actions';
import { ThemeColors } from '../theme';
import { CloseXIcon, CopyIcon, ShareIcon } from './Icons';

export interface ArtifactPayload {
  title: string;
  language: string;
  content: string;
}

interface Props {
  artifact: ArtifactPayload | null;
  colors: ThemeColors;
  onClose: () => void;
}

/**
 * Claude-style full-screen Artifact / Code Canvas viewer with
 * copy, share, and toggleable line numbers.
 */
export function ArtifactModal({ artifact, colors, onClose }: Props) {
  const insets = useSafeAreaInsets();
  const [copied, setCopied] = useState(false);
  const [showLineNumbers, setShowLineNumbers] = useState(true);

  if (!artifact) return null;
  const lines = artifact.content.split('\n');

  const handleCopy = async () => {
    const ok = await copyTextToClipboard(artifact.content);
    if (ok) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    }
  };

  const handleShare = async () => {
    try {
      await Share.share({
        title: artifact.title,
        message: artifact.content,
      });
    } catch {
      // ignore cancel
    }
  };

  return (
    <Modal
      visible={Boolean(artifact)}
      animationType="slide"
      onRequestClose={onClose}>
      <View
        style={[
          styles.root,
          {
            backgroundColor: colors.bg,
            paddingTop: insets.top,
            paddingBottom: insets.bottom,
          },
        ]}>
        <View style={[styles.header, { borderBottomColor: colors.border }]}>
          <View style={styles.titleWrap}>
            <Text style={[styles.title, { color: colors.textPrimary }]} numberOfLines={1}>
              {artifact.title}
            </Text>
            <Text style={[styles.meta, { color: colors.textSecondary }]}>
              {artifact.language || 'text'} · {lines.length} lines
            </Text>
          </View>

          <View style={styles.actions}>
            <Pressable
              onPress={() => setShowLineNumbers(v => !v)}
              style={[
                styles.chipBtn,
                { backgroundColor: colors.card, borderColor: colors.border },
              ]}>
              <Text style={[styles.chipText, { color: colors.textSecondary }]}>
                {showLineNumbers ? '# On' : '# Off'}
              </Text>
            </Pressable>

            <Pressable
              onPress={handleCopy}
              style={[
                styles.chipBtn,
                { backgroundColor: colors.card, borderColor: colors.border },
              ]}>
              <CopyIcon size={13} color={colors.textPrimary} bgColor={colors.card} />
              <Text style={[styles.chipText, { color: colors.textPrimary }]}>
                {copied ? 'Copied' : 'Copy'}
              </Text>
            </Pressable>

            <Pressable
              onPress={handleShare}
              style={[
                styles.chipBtn,
                { backgroundColor: colors.card, borderColor: colors.border },
              ]}>
              <ShareIcon size={13} color={colors.textPrimary} />
            </Pressable>

            <Pressable
              onPress={onClose}
              style={[
                styles.closeBtn,
                { backgroundColor: colors.cardElevated, borderColor: colors.border },
              ]}>
              <CloseXIcon size={15} color={colors.textPrimary} />
            </Pressable>
          </View>
        </View>

        <ScrollView style={styles.verticalScroll} contentContainerStyle={styles.bodyPad}>
          <ScrollView horizontal showsHorizontalScrollIndicator>
            <View>
              {lines.map((line, idx) => (
                <View key={idx} style={styles.codeRow}>
                  {showLineNumbers ? (
                    <Text style={[styles.lineNum, { color: colors.textMuted }]}>
                      {String(idx + 1).padStart(3, ' ')}
                    </Text>
                  ) : null}
                  <Text
                    selectable
                    selectionColor={colors.selection}
                    style={[styles.codeLine, { color: colors.codeText }]}>
                    {line || ' '}
                  </Text>
                </View>
              ))}
            </View>
          </ScrollView>
        </ScrollView>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 14,
    paddingVertical: 12,
    borderBottomWidth: StyleSheet.hairlineWidth,
    gap: 10,
  },
  titleWrap: { flex: 1 },
  title: { fontSize: 15.5, fontWeight: '700' },
  meta: { fontSize: 11.5, marginTop: 2, textTransform: 'uppercase' },
  actions: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  chipBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    paddingHorizontal: 10,
    paddingVertical: 7,
    borderRadius: 10,
    borderWidth: 1,
  },
  chipText: { fontSize: 12, fontWeight: '600' },
  closeBtn: {
    width: 32,
    height: 32,
    borderRadius: 16,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  verticalScroll: { flex: 1 },
  bodyPad: { padding: 16 },
  codeRow: { flexDirection: 'row', alignItems: 'flex-start' },
  lineNum: {
    fontFamily: 'monospace',
    fontSize: 12.5,
    lineHeight: 20,
    width: 34,
    marginRight: 10,
    textAlign: 'right',
  },
  codeLine: {
    fontFamily: 'monospace',
    fontSize: 13,
    lineHeight: 20,
  },
});

