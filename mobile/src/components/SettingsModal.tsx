import React, {useCallback, useEffect, useState} from 'react';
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
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {
  ApiError,
  CustomInstructions,
  MemoryItem,
  createMemory,
  deleteMemory,
  fetchCustomInstructions,
  fetchMemories,
  saveCustomInstructions,
  updateMemory,
} from '../api';
import {DEFAULT_BACKEND_URL} from '../backendConfig';
import {
  SpeechRateOption,
  ThemeMode,
  VoicePreferenceMap,
  VoiceSource,
  VoiceTone,
  loadCachedInstructions,
  saveCachedInstructions,
} from '../storage';
import {ThemeColors, getTheme} from '../theme';
import {
  AppLanguage,
  LANGUAGES,
  SPEECH_RATE_PRESETS,
  TtsVoiceInfo,
  VOICE_TONE_PRESETS,
  VoiceInspection,
  formatVoiceLabel,
  inspectTtsCapabilities,
  previewVoice,
  requestInstallVoiceData,
  speakNatural,
  stopSpeaking,
} from '../voice';
import {PlayTriangleIcon, StopSquareIcon} from './Icons';

interface SettingsModalProps {
  visible: boolean;
  onClose: () => void;
  themeMode: ThemeMode;
  language: AppLanguage;
  voiceSource: VoiceSource;
  voiceMap: VoicePreferenceMap;
  voiceTone: VoiceTone;
  speechRate?: SpeechRateOption;
  wakePhraseEnabled: boolean;
  baseUrl: string;
  token: string;
  conn: 'checking' | 'online' | 'offline';
  onSave: (next: {
    themeMode: ThemeMode;
    language: AppLanguage;
    voiceSource: VoiceSource;
    voiceMap: VoicePreferenceMap;
    voiceTone: VoiceTone;
    speechRate: SpeechRateOption;
    wakePhraseEnabled: boolean;
    baseUrl: string;
    token: string;
  }) => Promise<void>;
  onClearHistory: () => Promise<void>;
}

export function SettingsModal({
  visible,
  onClose,
  themeMode: initialThemeMode,
  language: initialLanguage,
  voiceSource: initialVoiceSource,
  voiceMap: initialVoiceMap,
  voiceTone: initialVoiceTone,
  speechRate: initialSpeechRate = 1.0,
  wakePhraseEnabled: initialWakePhrase,
  baseUrl: initialBaseUrl,
  token: initialToken,
  conn,
  onSave,
  onClearHistory,
}: SettingsModalProps) {
  const insets = useSafeAreaInsets();
  const [themeMode, setThemeMode] = useState<ThemeMode>(initialThemeMode);
  const [language, setLanguage] = useState<AppLanguage>(initialLanguage);
  const [voiceSource, setVoiceSource] = useState<VoiceSource>(initialVoiceSource);
  const [voiceMap, setVoiceMap] = useState<VoicePreferenceMap>(initialVoiceMap);
  const [voiceTone, setVoiceTone] = useState<VoiceTone>(initialVoiceTone);
  const [speechRate, setSpeechRate] = useState<SpeechRateOption>(initialSpeechRate);
  const [ttsInspection, setTtsInspection] = useState<VoiceInspection | null>(null);
  const [inspectingTts, setInspectingTts] = useState(false);
  const [wakePhraseEnabled, setWakePhraseEnabled] = useState(initialWakePhrase);
  const [url, setUrl] = useState(initialBaseUrl);
  const [tok, setTok] = useState(initialToken);
  const [devTaps, setDevTaps] = useState(0);
  const [showServerConfig, setShowServerConfig] = useState(false);
  const [saving, setSaving] = useState(false);
  const [previewing, setPreviewing] = useState(false);

  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [loadingMemories, setLoadingMemories] = useState(false);
  const [memoryError, setMemoryError] = useState('');
  const [newMemoryText, setNewMemoryText] = useState('');
  const [newMemoryTier, setNewMemoryTier] = useState<'personal' | 'contextual'>('personal');
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editingText, setEditingText] = useState('');
  const [memoryBusy, setMemoryBusy] = useState(false);
  const [aboutUser, setAboutUser] = useState('');
  const [responseStyle, setResponseStyle] = useState('');

  const refreshProfile = useCallback(async (activeUrl: string, activeTok: string) => {
    const cached = await loadCachedInstructions();
    setAboutUser(cached.about_user);
    setResponseStyle(cached.response_style);
    try {
      const remote: CustomInstructions = await fetchCustomInstructions(
        activeUrl,
        activeTok || undefined,
      );
      if (remote.about_user || remote.response_style) {
        setAboutUser(remote.about_user);
        setResponseStyle(remote.response_style);
        await saveCachedInstructions(remote);
      }
    } catch {
      // non-fatal when offline
    }
  }, []);

  const refreshMemories = useCallback(async (activeUrl: string, activeTok: string) => {
    setLoadingMemories(true);
    setMemoryError('');
    try {
      const list = await fetchMemories(activeUrl, activeTok || undefined);
      setMemories(list);
    } catch (err) {
      setMemoryError(
        err instanceof ApiError ? err.message : 'Unable to reach memory storage right now.',
      );
    } finally {
      setLoadingMemories(false);
    }
  }, []);

  useEffect(() => {
    if (visible) {
      setThemeMode(initialThemeMode);
      setLanguage(initialLanguage);
      setVoiceSource(initialVoiceSource);
      setVoiceMap(initialVoiceMap || {});
      setVoiceTone(initialVoiceTone || 'deep');
      setSpeechRate(initialSpeechRate || 1.0);
      setWakePhraseEnabled(initialWakePhrase);
      setUrl(initialBaseUrl);
      setTok(initialToken);
      setDevTaps(0);
      setShowServerConfig(false);
      setEditingId(null);
      setEditingText('');
      setNewMemoryText('');
      setMemoryError('');
      refreshMemories(initialBaseUrl || DEFAULT_BACKEND_URL, initialToken);
      refreshProfile(initialBaseUrl || DEFAULT_BACKEND_URL, initialToken);
    }
  }, [
    visible,
    initialThemeMode,
    initialLanguage,
    initialVoiceSource,
    initialVoiceMap,
    initialVoiceTone,
    initialSpeechRate,
    initialWakePhrase,
    initialBaseUrl,
    initialToken,
    refreshMemories,
  ]);

  useEffect(() => {
    if (!visible) return;
    let cancelled = false;
    setInspectingTts(true);
    inspectTtsCapabilities(language)
      .then(res => {
        if (!cancelled) setTtsInspection(res);
      })
      .catch(() => {
        if (!cancelled) setTtsInspection(null);
      })
      .finally(() => {
        if (!cancelled) setInspectingTts(false);
      });
    return () => {
      cancelled = true;
    };
  }, [visible, language]);

  const colors: ThemeColors = getTheme(themeMode);
  const selectedVoiceId = voiceMap[language];
  const activeUrl = url.trim() || DEFAULT_BACKEND_URL;
  const activeTok = tok.trim();

  const handleAddMemory = async () => {
    const clean = newMemoryText.trim();
    if (!clean || memoryBusy) return;
    setMemoryBusy(true);
    setMemoryError('');
    try {
      await createMemory(activeUrl, clean, newMemoryTier, activeTok || undefined);
      setNewMemoryText('');
      await refreshMemories(activeUrl, activeTok);
    } catch (err) {
      setMemoryError(err instanceof ApiError ? err.message : 'Could not save memory.');
    } finally {
      setMemoryBusy(false);
    }
  };

  const handleUpdateMemory = async (id: number) => {
    const clean = editingText.trim();
    if (!clean || memoryBusy) return;
    setMemoryBusy(true);
    setMemoryError('');
    try {
      await updateMemory(activeUrl, id, clean, undefined, activeTok || undefined);
      setEditingId(null);
      setEditingText('');
      await refreshMemories(activeUrl, activeTok);
    } catch (err) {
      setMemoryError(err instanceof ApiError ? err.message : 'Could not update memory.');
    } finally {
      setMemoryBusy(false);
    }
  };

  const handleDeleteMemory = async (id: number) => {
    if (memoryBusy) return;
    setMemoryBusy(true);
    setMemoryError('');
    try {
      await deleteMemory(activeUrl, id, activeTok || undefined);
      setMemories(prev => prev.filter(m => m.id !== id));
    } catch (err) {
      setMemoryError(err instanceof ApiError ? err.message : 'Could not delete memory.');
    } finally {
      setMemoryBusy(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      const nextProfile = {
        about_user: aboutUser.trim(),
        response_style: responseStyle.trim(),
      };
      await saveCachedInstructions(nextProfile);
      saveCustomInstructions(activeUrl, nextProfile, activeTok || undefined).catch(() => {});
      await onSave({
        themeMode,
        language,
        voiceSource,
        voiceMap,
        voiceTone,
        speechRate,
        wakePhraseEnabled,
        baseUrl: activeUrl,
        token: activeTok,
      });
      onClose();
    } finally {
      setSaving(false);
    }
  };

  const handlePreview = async () => {
    if (previewing) {
      await stopSpeaking();
      setPreviewing(false);
      return;
    }
    setPreviewing(true);
    const sample =
      language === 'ta'
        ? 'வணக்கம், நான் ஆல்பிரட். உங்களுக்கு என்ன உதவி வேண்டும்?'
        : language === 'hi'
          ? 'नमस्ते, मैं अल्फ्रेड हूँ। बताइए मैं आपकी क्या मदद कर सकता हूँ?'
          : 'Good evening. I am Alfred, ready whenever you need me.';
    try {
      if (voiceSource === 'aura') {
        await speakNatural(sample, language, {
          baseUrl: activeUrl,
          token: activeTok || undefined,
          voiceSource: 'aura',
          preferredVoiceId: selectedVoiceId,
          voiceTone,
          speechRate,
        });
      } else {
        await previewVoice(language, selectedVoiceId, voiceTone, speechRate);
      }
    } finally {
      setPreviewing(false);
    }
  };

  const statusText =
    conn === 'online'
      ? 'Connected'
      : conn === 'checking'
        ? 'Checking...'
        : 'Offline';

  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onClose}>
      <View style={styles.backdrop}>
        <View
          style={[
            styles.sheet,
            {backgroundColor: colors.surface, borderColor: colors.border},
          ]}>
          <View style={styles.headerRow}>
            <Text style={[styles.title, {color: colors.textPrimary}]}>Settings</Text>
            <View
              style={[
                styles.statusBadge,
                {backgroundColor: colors.cardElevated, borderColor: colors.border},
              ]}>
              <View
                style={[
                  styles.statusDot,
                  {
                    backgroundColor:
                      conn === 'online' ? colors.textPrimary : colors.textMuted,
                  },
                ]}
              />
              <Text style={[styles.statusLabel, {color: colors.textSecondary}]}>
                {statusText}
              </Text>
            </View>
          </View>

          <ScrollView
            style={styles.scrollBody}
            contentContainerStyle={styles.scrollContent}
            keyboardShouldPersistTaps="handled"
            showsVerticalScrollIndicator={false}>
            <Text style={[styles.sectionLabel, {color: colors.textSecondary}]}>
              Appearance
            </Text>
            <View style={styles.pillRow}>
              {(['dark', 'light'] as ThemeMode[]).map(mode => {
                const active = themeMode === mode;
                return (
                  <Pressable
                    key={mode}
                    onPress={() => setThemeMode(mode)}
                    style={[
                      styles.pill,
                      {
                        backgroundColor: active ? colors.accent : colors.card,
                        borderColor: active ? colors.accent : colors.border,
                      },
                    ]}>
                    <Text
                      style={[
                        styles.pillText,
                        {color: active ? colors.accentText : colors.textSecondary},
                      ]}>
                      {mode === 'dark' ? 'Dark Mode' : 'Light Mode'}
                    </Text>
                  </Pressable>
                );
              })}
            </View>

            <Text style={[styles.sectionLabel, {color: colors.textSecondary}]}>
              Language
            </Text>
            <View style={styles.pillRow}>
              {LANGUAGES.map(l => {
                const active = language === l.code;
                return (
                  <Pressable
                    key={l.code}
                    onPress={() => setLanguage(l.code)}
                    style={[
                      styles.pill,
                      {
                        backgroundColor: active ? colors.accent : colors.card,
                        borderColor: active ? colors.accent : colors.border,
                      },
                    ]}>
                    <Text
                      style={[
                        styles.pillText,
                        {color: active ? colors.accentText : colors.textSecondary},
                      ]}>
                      {l.label}
                    </Text>
                  </Pressable>
                );
              })}
            </View>

            <Text style={[styles.sectionLabel, {color: colors.textSecondary}]}>
              Voice
            </Text>
            <View style={styles.pillRow}>
              <Pressable
                onPress={() => setVoiceSource('aura')}
                style={[
                  styles.pill,
                  {
                    backgroundColor:
                      voiceSource === 'aura' ? colors.accent : colors.card,
                    borderColor:
                      voiceSource === 'aura' ? colors.accent : colors.border,
                  },
                ]}>
                <Text
                  style={[
                    styles.pillText,
                    {
                      color:
                        voiceSource === 'aura'
                          ? colors.accentText
                          : colors.textSecondary,
                    },
                  ]}>
                  Server Voice (Online)
                </Text>
              </Pressable>
              <Pressable
                onPress={() => setVoiceSource('device')}
                style={[
                  styles.pill,
                  {
                    backgroundColor:
                      voiceSource === 'device' ? colors.accent : colors.card,
                    borderColor:
                      voiceSource === 'device' ? colors.accent : colors.border,
                  },
                ]}>
                <Text
                  style={[
                    styles.pillText,
                    {
                      color:
                        voiceSource === 'device'
                          ? colors.accentText
                          : colors.textSecondary,
                    },
                  ]}>
                  Android Native TTS
                </Text>
              </Pressable>
            </View>

            {voiceSource === 'device' ? (
              <View
                style={[
                  styles.nativeTtsBox,
                  {backgroundColor: colors.card, borderColor: colors.border},
                ]}>
                <Text style={[styles.nativeMetaText, {color: colors.textSecondary}]}>
                  {inspectingTts
                    ? 'Inspecting Android TTS engines...'
                    : ttsInspection?.initialized
                      ? `Engine: ${ttsInspection.activeEngine?.label ?? 'Android TTS'} (${ttsInspection.voicesForLanguage.length} installed for ${language.toUpperCase()})`
                      : 'Android TTS status unavailable in this environment.'}
                </Text>

                {ttsInspection && !ttsInspection.missingLanguageVoice ? (
                  <View style={[styles.pillRow, {marginTop: 8}]}>
                    <Pressable
                      onPress={() =>
                        setVoiceMap(prev => {
                          const next = {...prev};
                          delete next[language];
                          return next;
                        })
                      }
                      style={[
                        styles.pill,
                        {
                          backgroundColor: !selectedVoiceId
                            ? colors.accent
                            : colors.cardElevated,
                          borderColor: !selectedVoiceId
                            ? colors.accent
                            : colors.border,
                        },
                      ]}>
                      <Text
                        style={[
                          styles.pillText,
                          {
                            fontSize: 12,
                            color: !selectedVoiceId
                              ? colors.accentText
                              : colors.textSecondary,
                          },
                        ]}>
                        Auto (Best Installed)
                      </Text>
                    </Pressable>
                    {ttsInspection.voicesForLanguage.slice(0, 6).map((v: TtsVoiceInfo) => {
                      const active = selectedVoiceId === v.id;
                      return (
                        <Pressable
                          key={v.id}
                          onPress={() =>
                            setVoiceMap(prev => ({...prev, [language]: v.id}))
                          }
                          style={[
                            styles.pill,
                            {
                              backgroundColor: active
                                ? colors.accent
                                : colors.cardElevated,
                              borderColor: active ? colors.accent : colors.border,
                            },
                          ]}>
                          <Text
                            style={[
                              styles.pillText,
                              {
                                fontSize: 12,
                                color: active
                                  ? colors.accentText
                                  : colors.textSecondary,
                              },
                            ]}>
                            {formatVoiceLabel(v)}
                          </Text>
                        </Pressable>
                      );
                    })}
                  </View>
                ) : ttsInspection?.initialized && ttsInspection.missingLanguageVoice ? (
                  <View style={{marginTop: 8}}>
                    <Text style={[styles.nativeMetaText, {color: colors.textMuted}]}>
                      No offline {LANGUAGES.find(l => l.code === language)?.label ?? language} voice installed on this phone — falling back safely when speaking.
                    </Text>
                    <Pressable
                      onPress={() => requestInstallVoiceData()}
                      style={[
                        styles.previewBtn,
                        {
                          backgroundColor: colors.cardElevated,
                          borderColor: colors.borderStrong,
                        },
                      ]}>
                      <Text style={[styles.previewText, {color: colors.textPrimary, fontSize: 12}]}>
                        Install Android Voice Data
                      </Text>
                    </Pressable>
                  </View>
                ) : null}

                <Text style={[styles.nativeMetaText, {color: colors.textSecondary, marginTop: 10}]}>
                  Native Voice Tone
                </Text>
                <View style={[styles.pillRow, {marginTop: 6}]}>
                  {(['deep', 'warm', 'standard'] as VoiceTone[]).map(t => {
                    const active = voiceTone === t;
                    return (
                      <Pressable
                        key={t}
                        onPress={() => setVoiceTone(t)}
                        style={[
                          styles.pill,
                          {
                            backgroundColor: active
                              ? colors.accent
                              : colors.cardElevated,
                            borderColor: active ? colors.accent : colors.border,
                          },
                        ]}>
                        <Text
                          style={[
                            styles.pillText,
                            {
                              fontSize: 12,
                              color: active
                                ? colors.accentText
                                : colors.textSecondary,
                            },
                          ]}>
                          {VOICE_TONE_PRESETS[t].label}
                        </Text>
                      </Pressable>
                    );
                  })}
                </View>
              </View>
            ) : null}

            <Text style={[styles.sectionLabel, {color: colors.textSecondary}]}>
              Speech Speed
            </Text>
            <View style={styles.pillRow}>
              {SPEECH_RATE_PRESETS.map(p => {
                const active = speechRate === p.value;
                return (
                  <Pressable
                    key={String(p.value)}
                    onPress={() => setSpeechRate(p.value)}
                    style={[
                      styles.pill,
                      {
                        backgroundColor: active ? colors.accent : colors.card,
                        borderColor: active ? colors.accent : colors.border,
                      },
                    ]}>
                    <Text
                      style={[
                        styles.pillText,
                        {
                          fontSize: 12.5,
                          color: active ? colors.accentText : colors.textSecondary,
                        },
                      ]}>
                      {p.label}
                    </Text>
                  </Pressable>
                );
              })}
            </View>

            <Pressable
              onPress={handlePreview}
              style={[
                styles.previewBtn,
                {backgroundColor: colors.card, borderColor: colors.border},
              ]}>
              {previewing ? (
                <StopSquareIcon size={13} color={colors.textPrimary} />
              ) : (
                <PlayTriangleIcon size={13} color={colors.textPrimary} />
              )}
              <Text style={[styles.previewText, {color: colors.textPrimary}]}>
                {previewing ? 'Stop Preview' : 'Preview Voice'}
              </Text>
            </Pressable>

            <View
              style={[
                styles.toggleRow,
                {backgroundColor: colors.card, borderColor: colors.border},
              ]}>
              <View style={styles.toggleInfo}>
                <Text style={[styles.toggleTitle, {color: colors.textPrimary}]}>
                  Alfred Wake Up (&quot;Hey Alfred&quot;)
                </Text>
                <Text style={[styles.toggleHint, {color: colors.textSecondary}]}>
                  Listens for &quot;Hey Alfred&quot; / &quot;Hello Alfred&quot; while the
                  app is open, and quits to Home on &quot;Alfred quit now&quot;.
                </Text>
              </View>
              <Pressable
                onPress={() => setWakePhraseEnabled(v => !v)}
                style={[
                  styles.switchPill,
                  {
                    backgroundColor: wakePhraseEnabled
                      ? colors.accent
                      : colors.cardElevated,
                    borderColor: wakePhraseEnabled
                      ? colors.accent
                      : colors.borderStrong,
                  },
                ]}>
                <Text
                  style={[
                    styles.switchText,
                    {
                      color: wakePhraseEnabled
                        ? colors.accentText
                        : colors.textSecondary,
                    },
                  ]}>
                  {wakePhraseEnabled ? 'On' : 'Off'}
                </Text>
              </Pressable>
            </View>

            <Text style={[styles.sectionLabel, {color: colors.textSecondary}]}>
              Personal &amp; Contextual Memories
            </Text>
            <View
              style={[
                styles.memoryBox,
                {backgroundColor: colors.card, borderColor: colors.border},
              ]}>
              <View style={styles.pillRow}>
                {(['personal', 'contextual'] as const).map(tierOpt => {
                  const active = newMemoryTier === tierOpt;
                  return (
                    <Pressable
                      key={tierOpt}
                      onPress={() => setNewMemoryTier(tierOpt)}
                      style={[
                        styles.miniPill,
                        {
                          backgroundColor: active ? colors.accent : colors.cardElevated,
                          borderColor: active ? colors.accent : colors.border,
                        },
                      ]}>
                      <Text
                        style={[
                          styles.miniPillText,
                          {color: active ? colors.accentText : colors.textSecondary},
                        ]}>
                        {tierOpt === 'personal' ? 'Personal' : 'Project / Task'}
                      </Text>
                    </Pressable>
                  );
                })}
              </View>

              <View style={styles.memoryAddRow}>
                <TextInput
                  value={newMemoryText}
                  onChangeText={setNewMemoryText}
                  placeholder="Add preference or project note (no secrets)"
                  placeholderTextColor={colors.textMuted}
                  style={[
                    styles.memoryInput,
                    {
                      backgroundColor: colors.bg,
                      color: colors.textPrimary,
                      borderColor: colors.border,
                    },
                  ]}
                />
                <Pressable
                  onPress={handleAddMemory}
                  disabled={memoryBusy || !newMemoryText.trim()}
                  style={[
                    styles.memoryAddBtn,
                    {backgroundColor: colors.accent},
                  ]}>
                  <Text style={[styles.memoryAddBtnText, {color: colors.accentText}]}>
                    Add
                  </Text>
                </Pressable>
              </View>

              {memoryError ? (
                <Text style={[styles.nativeMetaText, {color: colors.error, marginTop: 6}]}>
                  {memoryError}
                </Text>
              ) : null}

              {loadingMemories ? (
                <ActivityIndicator
                  size="small"
                  color={colors.textSecondary}
                  style={{marginTop: 8}}
                />
              ) : memories.length === 0 ? (
                <Text style={[styles.nativeMetaText, {color: colors.textMuted, marginTop: 8}]}>
                  No saved memories yet.
                </Text>
              ) : (
                <View style={styles.memoryList}>
                  {memories.slice(0, 12).map(m => (
                    <View
                      key={m.id}
                      style={[
                        styles.memoryItemRow,
                        {backgroundColor: colors.cardElevated, borderColor: colors.border},
                      ]}>
                      {editingId === m.id ? (
                        <View style={{flex: 1, gap: 6}}>
                          <TextInput
                            value={editingText}
                            onChangeText={setEditingText}
                            style={[
                              styles.memoryInput,
                              {
                                backgroundColor: colors.bg,
                                color: colors.textPrimary,
                                borderColor: colors.border,
                              },
                            ]}
                          />
                          <View style={styles.memoryItemActions}>
                            <Pressable onPress={() => handleUpdateMemory(m.id)}>
                              <Text style={[styles.memoryLink, {color: colors.textPrimary}]}>
                                Save
                              </Text>
                            </Pressable>
                            <Pressable
                              onPress={() => {
                                setEditingId(null);
                                setEditingText('');
                              }}>
                              <Text style={[styles.memoryLink, {color: colors.textSecondary}]}>
                                Cancel
                              </Text>
                            </Pressable>
                          </View>
                        </View>
                      ) : (
                        <>
                          <View style={{flex: 1}}>
                            <Text style={[styles.memoryTierTag, {color: colors.textMuted}]}>
                              {(m.tier || m.category || 'general').toUpperCase()}
                            </Text>
                            <Text style={[styles.memoryFactText, {color: colors.textPrimary}]}>
                              {m.fact_text}
                            </Text>
                          </View>
                          <View style={styles.memoryItemActions}>
                            <Pressable
                              onPress={() => {
                                setEditingId(m.id);
                                setEditingText(m.fact_text);
                              }}>
                              <Text style={[styles.memoryLink, {color: colors.textSecondary}]}>
                                Edit
                              </Text>
                            </Pressable>
                            <Pressable onPress={() => handleDeleteMemory(m.id)}>
                              <Text style={[styles.memoryLink, {color: colors.error}]}>
                                Delete
                              </Text>
                            </Pressable>
                          </View>
                        </>
                      )}
                    </View>
                  ))}
                </View>
              )}
            </View>

            <Text style={[styles.sectionLabel, {color: colors.textSecondary}]}>
              Custom Instructions
            </Text>
            <View
              style={[
                styles.memoryBox,
                {backgroundColor: colors.card, borderColor: colors.border},
              ]}>
              <Text style={[styles.nativeMetaText, {color: colors.textSecondary, marginBottom: 6}]}>
                What should Alfred know about you?
              </Text>
              <TextInput
                value={aboutUser}
                onChangeText={setAboutUser}
                multiline
                maxLength={1200}
                placeholder="Role, study focus, preferred stack, goals..."
                placeholderTextColor={colors.textMuted}
                style={[
                  styles.input,
                  {
                    backgroundColor: colors.bg,
                    color: colors.textPrimary,
                    borderColor: colors.border,
                    minHeight: 58,
                    textAlignVertical: 'top',
                  },
                ]}
              />
              <Text style={[styles.nativeMetaText, {color: colors.textSecondary, marginTop: 10, marginBottom: 6}]}>
                How should Alfred respond?
              </Text>
              <TextInput
                value={responseStyle}
                onChangeText={setResponseStyle}
                multiline
                maxLength={1200}
                placeholder="Concise, step-by-step, casual Tanglish, deep code detail..."
                placeholderTextColor={colors.textMuted}
                style={[
                  styles.input,
                  {
                    backgroundColor: colors.bg,
                    color: colors.textPrimary,
                    borderColor: colors.border,
                    minHeight: 58,
                    textAlignVertical: 'top',
                  },
                ]}
              />
            </View>

            <Pressable
              onPress={async () => {
                await onClearHistory();
                onClose();
              }}
              style={[
                styles.clearBtn,
                {backgroundColor: colors.card, borderColor: colors.border},
              ]}>
              <Text style={[styles.clearText, {color: colors.textSecondary}]}>
                Clear Current Chat
              </Text>
            </Pressable>

            <Pressable
              onPress={() => {
                const next = devTaps + 1;
                setDevTaps(next);
                if (next >= 3) {
                  setShowServerConfig(true);
                }
              }}
              style={styles.versionFooter}>
              <Text style={[styles.versionText, {color: colors.textMuted}]}>
                Alfred Mobile
              </Text>
            </Pressable>

            {showServerConfig ? (
              <View style={styles.devBox}>
                <View style={styles.devHeaderRow}>
                  <Text style={[styles.sectionLabel, {color: colors.textSecondary, marginTop: 6}]}>
                    Developer Backend Override
                  </Text>
                  <Pressable onPress={() => setUrl(DEFAULT_BACKEND_URL)}>
                    <Text style={[styles.memoryLink, {color: colors.textSecondary}]}>
                      Reset Default
                    </Text>
                  </Pressable>
                </View>
                <TextInput
                  value={url}
                  onChangeText={setUrl}
                  placeholder={`https://your-backend-url or ${DEFAULT_BACKEND_URL}`}
                  placeholderTextColor={colors.textMuted}
                  autoCapitalize="none"
                  autoCorrect={false}
                  style={[
                    styles.input,
                    {
                      backgroundColor: colors.bg,
                      color: colors.textPrimary,
                      borderColor: colors.border,
                    },
                  ]}
                />
                <TextInput
                  value={tok}
                  onChangeText={setTok}
                  placeholder="Bearer token (optional)"
                  placeholderTextColor={colors.textMuted}
                  autoCapitalize="none"
                  autoCorrect={false}
                  secureTextEntry
                  style={[
                    styles.input,
                    {
                      backgroundColor: colors.bg,
                      color: colors.textPrimary,
                      borderColor: colors.border,
                      marginTop: 8,
                    },
                  ]}
                />
              </View>
            ) : null}
          </ScrollView>

          <View
            style={[
              styles.footerRow,
              {
                borderTopColor: colors.border,
                paddingBottom: Math.max(insets.bottom + 8, 16),
              },
            ]}>
            <Pressable
              onPress={onClose}
              style={[
                styles.actionBtn,
                {backgroundColor: colors.card, borderColor: colors.border},
              ]}>
              <Text style={[styles.actionText, {color: colors.textPrimary}]}>
                Cancel
              </Text>
            </Pressable>
            <Pressable
              onPress={handleSave}
              disabled={saving}
              style={[
                styles.actionBtn,
                {backgroundColor: colors.accent, borderColor: colors.accent},
              ]}>
              {saving ? (
                <ActivityIndicator color={colors.accentText} size="small" />
              ) : (
                <Text style={[styles.actionText, {color: colors.accentText}]}>
                  Save
                </Text>
              )}
            </Pressable>
          </View>
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: {
    flex: 1,
    backgroundColor: 'rgba(0, 0, 0, 0.72)',
    justifyContent: 'flex-end',
  },
  sheet: {
    borderTopLeftRadius: 24,
    borderTopRightRadius: 24,
    borderTopWidth: 1,
    maxHeight: '88%',
    paddingTop: 20,
  },
  headerRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 22,
    paddingBottom: 12,
  },
  title: {
    fontSize: 20,
    fontWeight: '700',
  },
  statusBadge: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: 999,
    borderWidth: 1,
  },
  statusDot: {
    width: 7,
    height: 7,
    borderRadius: 3.5,
  },
  statusLabel: {
    fontSize: 12,
    fontWeight: '500',
  },
  scrollBody: {
    paddingHorizontal: 22,
  },
  scrollContent: {
    paddingBottom: 18,
  },
  sectionLabel: {
    fontSize: 12.5,
    fontWeight: '600',
    marginTop: 16,
    marginBottom: 8,
    letterSpacing: 0.4,
  },
  pillRow: {
    flexDirection: 'row',
    gap: 8,
    flexWrap: 'wrap',
  },
  pill: {
    paddingHorizontal: 14,
    paddingVertical: 9,
    borderRadius: 999,
    borderWidth: 1,
  },
  pillText: {
    fontSize: 13.5,
    fontWeight: '600',
  },
  miniPill: {
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: 999,
    borderWidth: 1,
  },
  miniPillText: {
    fontSize: 11.5,
    fontWeight: '600',
  },
  previewBtn: {
    marginTop: 10,
    alignSelf: 'flex-start',
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    paddingHorizontal: 14,
    paddingVertical: 9,
    borderRadius: 999,
    borderWidth: 1,
  },
  previewText: {
    fontSize: 13,
    fontWeight: '600',
  },
  nativeTtsBox: {
    marginTop: 10,
    borderRadius: 14,
    borderWidth: 1,
    padding: 12,
  },
  nativeMetaText: {
    fontSize: 12,
    lineHeight: 17,
  },
  memoryBox: {
    borderRadius: 14,
    borderWidth: 1,
    padding: 12,
  },
  memoryAddRow: {
    flexDirection: 'row',
    gap: 8,
    marginTop: 10,
    alignItems: 'center',
  },
  memoryInput: {
    flex: 1,
    borderRadius: 10,
    borderWidth: 1,
    paddingHorizontal: 11,
    paddingVertical: 8,
    fontSize: 13,
  },
  memoryAddBtn: {
    paddingHorizontal: 14,
    paddingVertical: 9,
    borderRadius: 10,
  },
  memoryAddBtnText: {
    fontSize: 13,
    fontWeight: '600',
  },
  memoryList: {
    marginTop: 10,
    gap: 8,
  },
  memoryItemRow: {
    borderRadius: 10,
    borderWidth: 1,
    padding: 10,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
  },
  memoryTierTag: {
    fontSize: 10,
    fontWeight: '700',
    letterSpacing: 0.4,
  },
  memoryFactText: {
    fontSize: 13,
    lineHeight: 18,
    marginTop: 2,
  },
  memoryItemActions: {
    flexDirection: 'row',
    gap: 12,
    alignItems: 'center',
  },
  memoryLink: {
    fontSize: 12,
    fontWeight: '600',
  },
  toggleRow: {
    marginTop: 18,
    borderRadius: 16,
    borderWidth: 1,
    padding: 14,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
  },
  toggleInfo: {
    flex: 1,
  },
  toggleTitle: {
    fontSize: 14.5,
    fontWeight: '600',
  },
  toggleHint: {
    fontSize: 12,
    lineHeight: 17,
    marginTop: 4,
  },
  switchPill: {
    minWidth: 52,
    paddingHorizontal: 12,
    paddingVertical: 7,
    borderRadius: 999,
    borderWidth: 1,
    alignItems: 'center',
  },
  switchText: {
    fontSize: 12.5,
    fontWeight: '700',
  },
  clearBtn: {
    marginTop: 16,
    paddingVertical: 12,
    borderRadius: 12,
    borderWidth: 1,
    alignItems: 'center',
  },
  clearText: {
    fontSize: 13.5,
    fontWeight: '600',
  },
  versionFooter: {
    marginTop: 16,
    alignItems: 'center',
    paddingVertical: 6,
  },
  versionText: {
    fontSize: 11.5,
    letterSpacing: 0.5,
  },
  devBox: {
    marginTop: 8,
  },
  devHeaderRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: 8,
  },
  input: {
    borderRadius: 12,
    borderWidth: 1,
    paddingHorizontal: 14,
    paddingVertical: 11,
    fontSize: 14,
  },
  footerRow: {
    flexDirection: 'row',
    gap: 10,
    paddingHorizontal: 22,
    paddingTop: 14,
    borderTopWidth: 1,
  },
  actionBtn: {
    flex: 1,
    paddingVertical: 13,
    borderRadius: 14,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  actionText: {
    fontSize: 15,
    fontWeight: '600',
  },
});
