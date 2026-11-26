import React, {useCallback, useEffect, useRef, useState} from 'react';
import {
  ActivityIndicator,
  FlatList,
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  SafeAreaView,
  StatusBar,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import {checkHealth, sendChat, ApiError} from './src/api';
import {
  clearSessionId,
  loadBaseUrl,
  loadLanguage,
  loadSessionId,
  loadToken,
  saveBaseUrl,
  saveLanguage,
  saveSessionId,
  saveToken,
} from './src/storage';
import {
  AppLanguage,
  LANGUAGES,
  destroyVoice,
  ensureMicPermission,
  initVoiceHandlers,
  localeFor,
  onTtsFinish,
  speak,
  startListening,
  stopListening,
  stopSpeaking,
} from './src/voice';

interface Message {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  pending?: boolean;
  error?: boolean;
}

type ConnState = 'checking' | 'online' | 'offline';

export default function App() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [conn, setConn] = useState<ConnState>('checking');
  const [backendName, setBackendName] = useState<string | null>(null);
  const [baseUrl, setBaseUrl] = useState('');
  const [token, setToken] = useState('');
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [settingsUrl, setSettingsUrl] = useState('');
  const [settingsToken, setSettingsToken] = useState('');
  const [language, setLanguage] = useState<AppLanguage>('en');
  const [settingsLang, setSettingsLang] = useState<AppLanguage>('en');
  const [listening, setListening] = useState(false);
  const [partialText, setPartialText] = useState('');
  const [speaking, setSpeaking] = useState(false);
  const langRef = useRef<AppLanguage>('en');
  const sendRef = useRef<(text?: string) => void>(() => {});
  const listRef = useRef<FlatList<Message>>(null);
  const idCounter = useRef(0);

  const nextId = () => `m${++idCounter.current}`;

  const refreshHealth = useCallback(async (url: string, tok: string) => {
    try {
      await checkHealth(url, tok);
      setConn('online');
    } catch {
      setConn('offline');
    }
  }, []);

  useEffect(() => {
    (async () => {
      const [url, tok, sid, lang] = await Promise.all([
        loadBaseUrl(),
        loadToken(),
        loadSessionId(),
        loadLanguage(),
      ]);
      const appLang = (['en', 'ta', 'hi'].includes(lang)
        ? lang
        : 'en') as AppLanguage;
      setBaseUrl(url);
      setToken(tok);
      setSessionId(sid);
      setLanguage(appLang);
      setSettingsLang(appLang);
      langRef.current = appLang;
      setSettingsUrl(url);
      setSettingsToken(tok);
      await refreshHealth(url, tok);
    })();

    initVoiceHandlers({
      onResults: text => {
        setListening(false);
        setPartialText('');
        sendRef.current(text);
      },
      onPartial: setPartialText,
      onEnd: () => {
        setListening(false);
        setPartialText('');
      },
      onError: msg => {
        setListening(false);
        setPartialText('');
        setMessages(prev => [
          ...prev,
          {
            id: nextId(),
            role: 'assistant',
            text: `Voice input failed: ${msg}`,
            error: true,
          },
        ]);
      },
    });
    onTtsFinish(() => setSpeaking(false));
    return () => {
      destroyVoice();
      stopSpeaking();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshHealth]);

  const send = useCallback(
    async (overrideText?: string) => {
      const text = (overrideText ?? input).trim();
      if (!text || sending) return;
      setInput('');
      setPartialText('');
    const userMsg: Message = {id: nextId(), role: 'user', text};
    const pendingMsg: Message = {
      id: nextId(),
      role: 'assistant',
      text: '',
      pending: true,
    };
    setMessages(prev => [...prev, userMsg, pendingMsg]);
    setSending(true);
    try {
      const res = await sendChat(
        baseUrl,
        text,
        sessionId,
        token || undefined,
        langRef.current,
      );
      setSessionId(res.session_id);
      await saveSessionId(res.session_id);
      setBackendName(res.backend);
      setMessages(prev =>
        prev.map(m =>
          m.id === pendingMsg.id
            ? {id: m.id, role: 'assistant' as const, text: res.reply}
            : m,
        ),
      );
      setConn('online');
      // Voice-first: speak every reply. Failure to find a TTS voice for the
      // language is non-fatal — initTts falls back to en-US.
      setSpeaking(true);
      speak(res.reply, langRef.current)
        .catch(() => setSpeaking(false));
    } catch (err) {
      const detail =
        err instanceof ApiError ? err.message : 'Something went wrong.';
      setConn('offline');
      setMessages(prev =>
        prev.map(m =>
          m.id === pendingMsg.id
            ? {id: m.id, role: 'assistant' as const, text: detail, error: true}
            : m,
        ),
      );
    } finally {
      setSending(false);
    }
  }, [input, sending, baseUrl, sessionId, token]);

  useEffect(() => {
    sendRef.current = send;
  });

  const toggleMic = useCallback(async () => {
    // While Alfred is speaking, tapping the mic cuts him off and listens.
    if (speaking) {
      await stopSpeaking();
      setSpeaking(false);
    }
    if (listening) {
      await stopListening();
      setListening(false);
      setPartialText('');
      return;
    }
    const ok = await ensureMicPermission();
    if (!ok) {
      setMessages(prev => [
        ...prev,
        {
          id: nextId(),
          role: 'assistant',
          text: 'Microphone permission denied — enable it in Android settings.',
          error: true,
        },
      ]);
      return;
    }
    try {
      await startListening(langRef.current);
      setListening(true);
      setPartialText('');
    } catch {
      setMessages(prev => [
        ...prev,
        {
          id: nextId(),
          role: 'assistant',
          text: `Speech recognition unavailable for ${localeFor(
            langRef.current,
          )} on this device.`,
          error: true,
        },
      ]);
    }
  }, [listening, speaking]);

  const retry = useCallback(() => {
    const lastUser = [...messages].reverse().find(m => m.role === 'user');
    if (lastUser) {
      setInput(lastUser.text);
      setMessages(prev => prev.slice(0, -2));
    }
    refreshHealth(baseUrl, token);
  }, [messages, baseUrl, token, refreshHealth]);

  const newChat = useCallback(async () => {
    setMessages([]);
    setSessionId(null);
    await clearSessionId();
  }, []);

  const saveSettings = useCallback(async () => {
    const url = settingsUrl.trim().replace(/\/+$/, '');
    await saveBaseUrl(url);
    await saveToken(settingsToken);
    await saveLanguage(settingsLang);
    langRef.current = settingsLang;
    setLanguage(settingsLang);
    setBaseUrl(url);
    setToken(settingsToken);
    setShowSettings(false);
    await refreshHealth(url, settingsToken);
  }, [settingsUrl, settingsToken, settingsLang, refreshHealth]);

  const renderMessage = ({item}: {item: Message}) => (
    <View
      style={[
        styles.bubble,
        item.role === 'user' ? styles.bubbleUser : styles.bubbleAlfred,
        item.error && styles.bubbleError,
      ]}>
      {item.pending ? (
        <ActivityIndicator color="#a78bfa" />
      ) : (
        <Text style={styles.bubbleText}>{item.text}</Text>
      )}
      {item.role === 'assistant' && backendName && !item.pending && (
        <Text style={styles.bubbleMeta}>{backendName}</Text>
      )}
    </View>
  );

  return (
    <SafeAreaView style={styles.safe}>
      <StatusBar barStyle="light-content" />
      {/* header */}
      <View style={styles.header}>
        <View style={styles.headerLeft}>
          <View style={styles.logoDot} />
          <View>
            <Text style={styles.title}>Alfred</Text>
            <Text style={styles.subtitle}>
              {conn === 'checking'
                ? 'Connecting…'
                : conn === 'online'
                  ? 'Online'
                  : 'Offline'}
            </Text>
          </View>
        </View>
        <View style={styles.headerActions}>
          <Pressable onPress={newChat} style={styles.iconBtn} hitSlop={8}>
            <Text style={styles.iconBtnText}>＋</Text>
          </Pressable>
          <Pressable
            onPress={() => setShowSettings(true)}
            style={styles.iconBtn}
            hitSlop={8}>
            <Text style={styles.iconBtnText}>⚙</Text>
          </Pressable>
        </View>
      </View>

      {/* offline banner */}
      {conn === 'offline' && (
        <Pressable style={styles.offlineBanner} onPress={retry}>
          <Text style={styles.offlineText}>
            Backend unreachable — tap to retry
          </Text>
        </Pressable>
      )}

      {/* messages */}
      <FlatList
        ref={listRef}
        data={messages}
        keyExtractor={m => m.id}
        renderItem={renderMessage}
        contentContainerStyle={styles.list}
        onContentSizeChange={() =>
          listRef.current?.scrollToEnd({animated: false})
        }
        ListEmptyComponent={
          <View style={styles.empty}>
            <Text style={styles.emptyTitle}>How may I help?</Text>
            <Text style={styles.emptySub}>
              Ask Alfred anything — he replies in your language.
            </Text>
          </View>
        }
      />

      {/* input */}
      <KeyboardAvoidingView
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        {listening && (
          <View style={styles.listeningBar}>
            <ActivityIndicator color="#f87171" size="small" />
            <Text style={styles.listeningText} numberOfLines={1}>
              {partialText || 'Listening… tap mic to stop'}
            </Text>
          </View>
        )}
        {speaking && !listening && (
          <View style={styles.listeningBar}>
            <ActivityIndicator color="#a78bfa" size="small" />
            <Text style={styles.listeningText}>Alfred is speaking…</Text>
            <Pressable onPress={toggleMic} hitSlop={8}>
              <Text style={styles.stopSpeakText}>Stop</Text>
            </Pressable>
          </View>
        )}
        <View style={styles.inputBar}>
          <TextInput
            style={styles.input}
            value={input}
            onChangeText={setInput}
            placeholder={
              listening ? 'Hearing you…' : 'Message Alfred…'
            }
            placeholderTextColor="#64748b"
            multiline
            maxLength={4000}
            editable={!sending}
          />
          <Pressable
            style={[
              styles.micBtn,
              listening && styles.micBtnActive,
              speaking && styles.micBtnSpeak,
            ]}
            onPress={toggleMic}
            accessibilityLabel="Push to talk"
            accessibilityRole="button">
            <Text style={styles.micText}>{listening ? '■' : '🎤'}</Text>
          </Pressable>
          <Pressable
            style={[styles.sendBtn, (!input.trim() || sending) && styles.sendBtnOff]}
            onPress={() => send()}
            disabled={!input.trim() || sending}
            accessibilityLabel="Send message">
            {sending ? (
              <ActivityIndicator color="#fff" size="small" />
            ) : (
              <Text style={styles.sendText}>↑</Text>
            )}
          </Pressable>
        </View>
      </KeyboardAvoidingView>

      {/* settings modal */}
      <Modal
        visible={showSettings}
        transparent
        animationType="fade"
        onRequestClose={() => setShowSettings(false)}>
        <View style={styles.modalBackdrop}>
          <View style={styles.modalCard}>
            <Text style={styles.modalTitle}>Connection settings</Text>
            <Text style={styles.modalLabel}>Backend URL</Text>
            <TextInput
              style={styles.modalInput}
              value={settingsUrl}
              onChangeText={setSettingsUrl}
              placeholder="http://192.168.x.x:8000"
              placeholderTextColor="#64748b"
              autoCapitalize="none"
              autoCorrect={false}
              keyboardType="url"
            />
            <Text style={styles.modalLabel}>Access token (optional)</Text>
            <TextInput
              style={styles.modalInput}
              value={settingsToken}
              onChangeText={setSettingsToken}
              placeholder="Leave empty if not set"
              placeholderTextColor="#64748b"
              autoCapitalize="none"
              autoCorrect={false}
              secureTextEntry
            />
            <Text style={styles.modalLabel}>Language</Text>
            <View style={styles.langRow}>
              {LANGUAGES.map(l => (
                <Pressable
                  key={l.code}
                  style={[
                    styles.langChip,
                    settingsLang === l.code && styles.langChipActive,
                  ]}
                  onPress={() => setSettingsLang(l.code)}>
                  <Text
                    style={[
                      styles.langChipText,
                      settingsLang === l.code && styles.langChipTextActive,
                    ]}>
                    {l.label}
                  </Text>
                </Pressable>
              ))}
            </View>
            <View style={styles.modalButtons}>
              <Pressable
                style={styles.modalCancel}
                onPress={() => setShowSettings(false)}>
                <Text style={styles.modalCancelText}>Cancel</Text>
              </Pressable>
              <Pressable style={styles.modalSave} onPress={saveSettings}>
                <Text style={styles.modalSaveText}>Save</Text>
              </Pressable>
            </View>
          </View>
        </View>
      </Modal>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: {flex: 1, backgroundColor: '#0b1120'},
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: '#1e293b',
  },
  headerLeft: {flexDirection: 'row', alignItems: 'center', gap: 10},
  logoDot: {
    width: 12,
    height: 12,
    borderRadius: 6,
    backgroundColor: '#8b5cf6',
  },
  title: {color: '#f1f5f9', fontSize: 18, fontWeight: '700'},
  subtitle: {color: '#94a3b8', fontSize: 12, marginTop: 1},
  headerActions: {flexDirection: 'row', gap: 8},
  iconBtn: {
    width: 36,
    height: 36,
    borderRadius: 18,
    backgroundColor: '#1e293b',
    alignItems: 'center',
    justifyContent: 'center',
  },
  iconBtnText: {color: '#cbd5e1', fontSize: 18},
  offlineBanner: {
    backgroundColor: '#7f1d1d',
    paddingVertical: 8,
    alignItems: 'center',
  },
  offlineText: {color: '#fecaca', fontSize: 13},
  list: {padding: 16, flexGrow: 1},
  empty: {flex: 1, alignItems: 'center', justifyContent: 'center', padding: 32},
  emptyTitle: {color: '#f1f5f9', fontSize: 22, fontWeight: '600'},
  emptySub: {
    color: '#94a3b8',
    fontSize: 14,
    marginTop: 8,
    textAlign: 'center',
  },
  bubble: {
    maxWidth: '82%',
    borderRadius: 16,
    paddingHorizontal: 14,
    paddingVertical: 10,
    marginBottom: 10,
  },
  bubbleUser: {
    alignSelf: 'flex-end',
    backgroundColor: '#6d28d9',
    borderBottomRightRadius: 4,
  },
  bubbleAlfred: {
    alignSelf: 'flex-start',
    backgroundColor: '#1e293b',
    borderBottomLeftRadius: 4,
  },
  bubbleError: {backgroundColor: '#450a0a', borderColor: '#7f1d1d', borderWidth: 1},
  bubbleText: {color: '#f1f5f9', fontSize: 15, lineHeight: 21},
  bubbleMeta: {color: '#a78bfa', fontSize: 10, marginTop: 4},
  inputBar: {
    flexDirection: 'row',
    alignItems: 'flex-end',
    padding: 12,
    gap: 10,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: '#1e293b',
    backgroundColor: '#0f172a',
  },
  input: {
    flex: 1,
    backgroundColor: '#1e293b',
    borderRadius: 20,
    paddingHorizontal: 16,
    paddingVertical: 10,
    color: '#f1f5f9',
    fontSize: 15,
    maxHeight: 120,
  },
  sendBtn: {
    width: 44,
    height: 44,
    borderRadius: 22,
    backgroundColor: '#7c3aed',
    alignItems: 'center',
    justifyContent: 'center',
  },
  sendBtnOff: {backgroundColor: '#334155'},
  sendText: {color: '#fff', fontSize: 20, fontWeight: '700'},
  micBtn: {
    width: 44,
    height: 44,
    borderRadius: 22,
    backgroundColor: '#1e293b',
    alignItems: 'center',
    justifyContent: 'center',
  },
  micBtnActive: {backgroundColor: '#b91c1c'},
  micBtnSpeak: {backgroundColor: '#4c1d95'},
  micText: {fontSize: 18},
  listeningBar: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    paddingHorizontal: 16,
    paddingVertical: 8,
    backgroundColor: '#0f172a',
  },
  listeningText: {color: '#cbd5e1', fontSize: 13, flex: 1},
  stopSpeakText: {color: '#a78bfa', fontSize: 13, fontWeight: '600'},
  langRow: {flexDirection: 'row', gap: 8, marginTop: 4},
  langChip: {
    flex: 1,
    paddingVertical: 10,
    borderRadius: 10,
    backgroundColor: '#1e293b',
    alignItems: 'center',
  },
  langChipActive: {backgroundColor: '#7c3aed'},
  langChipText: {color: '#94a3b8', fontSize: 14},
  langChipTextActive: {color: '#fff', fontWeight: '600'},
  modalBackdrop: {
    flex: 1,
    backgroundColor: 'rgba(0,0,0,0.6)',
    justifyContent: 'center',
    padding: 24,
  },
  modalCard: {
    backgroundColor: '#0f172a',
    borderRadius: 16,
    padding: 20,
    borderWidth: 1,
    borderColor: '#1e293b',
  },
  modalTitle: {color: '#f1f5f9', fontSize: 18, fontWeight: '700', marginBottom: 16},
  modalLabel: {color: '#94a3b8', fontSize: 13, marginBottom: 6, marginTop: 8},
  modalInput: {
    backgroundColor: '#1e293b',
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 10,
    color: '#f1f5f9',
    fontSize: 15,
  },
  modalButtons: {flexDirection: 'row', justifyContent: 'flex-end', gap: 10, marginTop: 20},
  modalCancel: {
    paddingHorizontal: 16,
    paddingVertical: 10,
    borderRadius: 10,
    backgroundColor: '#1e293b',
  },
  modalCancelText: {color: '#cbd5e1', fontSize: 14},
  modalSave: {
    paddingHorizontal: 20,
    paddingVertical: 10,
    borderRadius: 10,
    backgroundColor: '#7c3aed',
  },
  modalSaveText: {color: '#fff', fontSize: 14, fontWeight: '600'},
});
