import React, { useMemo, useState } from 'react';
import {
  ActivityIndicator,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { ChatSessionSummary } from '../api';
import { ThemeColors } from '../theme';
import {
  AlfredLogo,
  CloseXIcon,
  NewChatBubbleIcon,
  PinIcon,
  SettingsGearIcon,
  TrashIcon,
} from './Icons';

interface Props {
  visible: boolean;
  colors: ThemeColors;
  sessions: ChatSessionSummary[];
  loading: boolean;
  activeSessionId: string | null;
  temporaryMode: boolean;
  searchQuery: string;
  onSearchChange: (q: string) => void;
  onSelectSession: (sessionId: string) => void;
  onNewChat: () => void;
  onToggleTemporary: () => void;
  onPinSession: (session: ChatSessionSummary) => void;
  onRenameSession: (sessionId: string, newTitle: string) => void;
  onDeleteSession: (sessionId: string) => void;
  onOpenSettings: () => void;
  onClose: () => void;
}

function groupLabelFor(isoStr: string, pinned: boolean): string {
  if (pinned) return 'Pinned';
  const dt = new Date(isoStr);
  if (Number.isNaN(dt.getTime())) return 'Recent';
  const now = new Date();
  const startToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const ts = dt.getTime();
  if (ts >= startToday) return 'Today';
  if (ts >= startToday - 86400000) return 'Yesterday';
  if (ts >= startToday - 7 * 86400000) return 'Previous 7 days';
  return 'Older';
}

export function HistoryDrawer({
  visible,
  colors,
  sessions,
  loading,
  activeSessionId,
  temporaryMode,
  searchQuery,
  onSearchChange,
  onSelectSession,
  onNewChat,
  onToggleTemporary,
  onPinSession,
  onRenameSession,
  onDeleteSession,
  onOpenSettings,
  onClose,
}: Props) {
  const insets = useSafeAreaInsets();
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameText, setRenameText] = useState('');

  const grouped = useMemo(() => {
    const order = ['Pinned', 'Today', 'Yesterday', 'Previous 7 days', 'Recent', 'Older'];
    const buckets: Record<string, ChatSessionSummary[]> = {};
    for (const s of sessions) {
      const grp = groupLabelFor(s.updated_at, Boolean(s.pinned));
      if (!buckets[grp]) buckets[grp] = [];
      buckets[grp].push(s);
    }
    return order
      .filter(k => (buckets[k] || []).length > 0)
      .map(k => ({ label: k, items: buckets[k] }));
  }, [sessions]);

  const submitRename = (sid: string) => {
    const clean = renameText.trim();
    if (clean) {
      onRenameSession(sid, clean);
    }
    setRenamingId(null);
    setRenameText('');
  };

  return (
    <Modal
      visible={visible}
      transparent
      animationType="fade"
      onRequestClose={onClose}>
      <View style={styles.overlayRow}>
        <View
          style={[
            styles.drawer,
            {
              backgroundColor: colors.surface,
              borderRightColor: colors.border,
              paddingTop: Math.max(insets.top + 8, 18),
              paddingBottom: Math.max(insets.bottom + 10, 16),
            },
          ]}>
          {/* Top bar */}
          <View style={styles.topRow}>
            <View style={styles.brandRow}>
              <AlfredLogo size={26} borderColor={colors.borderStrong} />
              <Text style={[styles.brandTitle, { color: colors.textPrimary }]}>
                Chats
              </Text>
            </View>
            <Pressable
              onPress={onClose}
              style={[
                styles.closeCircle,
                { backgroundColor: colors.card, borderColor: colors.border },
              ]}>
              <CloseXIcon size={14} color={colors.textPrimary} />
            </Pressable>
          </View>

          {/* Search chats */}
          <TextInput
            value={searchQuery}
            onChangeText={onSearchChange}
            placeholder="Search conversations..."
            placeholderTextColor={colors.textMuted}
            style={[
              styles.searchInput,
              {
                backgroundColor: colors.card,
                color: colors.textPrimary,
                borderColor: colors.border,
              },
            ]}
          />

          {/* Quick actions row */}
          <View style={styles.quickRow}>
            <Pressable
              onPress={() => {
                onNewChat();
                onClose();
              }}
              style={[
                styles.quickBtn,
                { backgroundColor: colors.accent, borderColor: colors.accent },
              ]}>
              <NewChatBubbleIcon size={15} color={colors.accentText} />
              <Text style={[styles.quickBtnText, { color: colors.accentText }]}>
                New chat
              </Text>
            </Pressable>

            <Pressable
              onPress={() => {
                onToggleTemporary();
                onClose();
              }}
              style={[
                styles.quickBtn,
                {
                  backgroundColor: temporaryMode ? colors.cardElevated : colors.card,
                  borderColor: temporaryMode ? colors.borderStrong : colors.border,
                },
              ]}>
              <Text style={[styles.quickBtnText, { color: colors.textPrimary }]}>
                {temporaryMode ? 'Exit Private' : 'Private Chat'}
              </Text>
            </Pressable>
          </View>

          {/* Session list */}
          <ScrollView style={styles.listScroll} showsVerticalScrollIndicator={false}>
            {loading && sessions.length === 0 ? (
              <ActivityIndicator
                size="small"
                color={colors.textSecondary}
                style={{ marginTop: 24 }}
              />
            ) : grouped.length === 0 ? (
              <Text style={[styles.emptyText, { color: colors.textMuted }]}>
                {searchQuery.trim()
                  ? 'No matching conversations found.'
                  : 'Your saved chats will appear here.'}
              </Text>
            ) : (
              grouped.map(group => (
                <View key={group.label} style={styles.groupBlock}>
                  <Text style={[styles.groupTitle, { color: colors.textMuted }]}>
                    {group.label}
                  </Text>
                  {group.items.map(s => {
                    const isActive = !temporaryMode && s.session_id === activeSessionId;
                    const isRenaming = renamingId === s.session_id;
                    return (
                      <View
                        key={s.session_id}
                        style={[
                          styles.sessionRow,
                          isActive && {
                            backgroundColor: colors.cardElevated,
                            borderColor: colors.borderStrong,
                          },
                          !isActive && {
                            backgroundColor: colors.card,
                            borderColor: colors.border,
                          },
                        ]}>
                        {isRenaming ? (
                          <View style={styles.renameRow}>
                            <TextInput
                              value={renameText}
                              onChangeText={setRenameText}
                              autoFocus
                              onSubmitEditing={() => submitRename(s.session_id)}
                              style={[
                                styles.renameInput,
                                {
                                  backgroundColor: colors.bg,
                                  color: colors.textPrimary,
                                  borderColor: colors.borderStrong,
                                },
                              ]}
                            />
                            <Pressable
                              onPress={() => submitRename(s.session_id)}
                              style={[styles.renameSave, { backgroundColor: colors.accent }]}>
                              <Text style={[styles.renameSaveText, { color: colors.accentText }]}>
                                Save
                              </Text>
                            </Pressable>
                          </View>
                        ) : (
                          <>
                            <Pressable
                              onPress={() => {
                                onSelectSession(s.session_id);
                                onClose();
                              }}
                              onLongPress={() => {
                                setRenamingId(s.session_id);
                                setRenameText(s.title);
                              }}
                              style={styles.sessionMain}>
                              <Text
                                numberOfLines={1}
                                style={[
                                  styles.sessionTitle,
                                  { color: colors.textPrimary },
                                ]}>
                                {s.title || 'New chat'}
                              </Text>
                              {s.preview ? (
                                <Text
                                  numberOfLines={1}
                                  style={[
                                    styles.sessionPreview,
                                    { color: colors.textMuted },
                                  ]}>
                                  {s.preview}
                                </Text>
                              ) : null}
                            </Pressable>

                            <View style={styles.sessionActions}>
                              <Pressable
                                onPress={() => onPinSession(s)}
                                hitSlop={6}
                                style={styles.miniActionBtn}>
                                <PinIcon
                                  size={13}
                                  color={s.pinned ? colors.textPrimary : colors.textMuted}
                                />
                              </Pressable>
                              <Pressable
                                onPress={() => {
                                  setRenamingId(s.session_id);
                                  setRenameText(s.title);
                                }}
                                hitSlop={6}
                                style={styles.miniActionBtn}>
                                <Text style={[styles.renameTag, { color: colors.textMuted }]}>
                                  Aa
                                </Text>
                              </Pressable>
                              <Pressable
                                onPress={() => onDeleteSession(s.session_id)}
                                hitSlop={6}
                                style={styles.miniActionBtn}>
                                <TrashIcon size={13} color={colors.textMuted} />
                              </Pressable>
                            </View>
                          </>
                        )}
                      </View>
                    );
                  })}
                </View>
              ))
            )}
          </ScrollView>

          {/* Footer Settings */}
          <Pressable
            onPress={() => {
              onClose();
              onOpenSettings();
            }}
            style={[
              styles.footerBtn,
              { backgroundColor: colors.card, borderColor: colors.border },
            ]}>
            <SettingsGearIcon size={17} color={colors.textPrimary} />
            <Text style={[styles.footerBtnText, { color: colors.textPrimary }]}>
              Settings, Memory &amp; Instructions
            </Text>
          </Pressable>
        </View>

        <Pressable style={styles.backdrop} onPress={onClose} />
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  overlayRow: {
    flex: 1,
    flexDirection: 'row',
    backgroundColor: 'rgba(0,0,0,0.58)',
  },
  drawer: {
    width: '84%',
    maxWidth: 340,
    borderRightWidth: 1,
    paddingHorizontal: 14,
  },
  backdrop: {
    flex: 1,
  },
  topRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: 12,
  },
  brandRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
  },
  brandTitle: {
    fontSize: 18,
    fontWeight: '700',
  },
  closeCircle: {
    width: 30,
    height: 30,
    borderRadius: 15,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  searchInput: {
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 9,
    fontSize: 14,
    marginBottom: 10,
  },
  quickRow: {
    flexDirection: 'row',
    gap: 8,
    marginBottom: 12,
  },
  quickBtn: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
    paddingVertical: 9,
    borderRadius: 12,
    borderWidth: 1,
  },
  quickBtnText: {
    fontSize: 13,
    fontWeight: '600',
  },
  listScroll: {
    flex: 1,
  },
  emptyText: {
    fontSize: 13,
    textAlign: 'center',
    marginTop: 28,
    lineHeight: 19,
  },
  groupBlock: {
    marginBottom: 12,
    gap: 6,
  },
  groupTitle: {
    fontSize: 11,
    fontWeight: '700',
    textTransform: 'uppercase',
    letterSpacing: 0.6,
    marginBottom: 2,
  },
  sessionRow: {
    flexDirection: 'row',
    alignItems: 'center',
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 10,
    paddingVertical: 9,
    gap: 6,
  },
  sessionMain: {
    flex: 1,
  },
  sessionTitle: {
    fontSize: 13.5,
    fontWeight: '600',
  },
  sessionPreview: {
    fontSize: 11.5,
    marginTop: 2,
  },
  sessionActions: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
  },
  miniActionBtn: {
    padding: 4,
  },
  renameTag: {
    fontSize: 11,
    fontWeight: '700',
  },
  renameRow: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
  },
  renameInput: {
    flex: 1,
    borderWidth: 1,
    borderRadius: 8,
    paddingHorizontal: 8,
    paddingVertical: 5,
    fontSize: 13,
  },
  renameSave: {
    borderRadius: 8,
    paddingHorizontal: 10,
    paddingVertical: 6,
  },
  renameSaveText: {
    fontSize: 12,
    fontWeight: '700',
  },
  footerBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 11,
    marginTop: 10,
  },
  footerBtnText: {
    fontSize: 13.5,
    fontWeight: '600',
  },
});

