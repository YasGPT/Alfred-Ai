import React, {useCallback, useEffect, useRef, useState} from 'react';
import {
  AppState,
  FlatList,
  Image,
  Keyboard,
  Linking,
  Modal,
  NativeScrollEvent,
  NativeSyntheticEvent,
  Platform,
  Pressable,
  ScrollView,
  Share,
  StatusBar,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import {
  SafeAreaProvider,
  useSafeAreaInsets,
} from 'react-native-safe-area-context';
import {
  ActionExecutionResult,
  AlfredAction,
  ContactMatch,
  PickedAttachment,
  capturePhotoAttachment,
  copyTextToClipboard,
  executeAlfredAction,
  executeDialNumber,
  formatActionSummary,
  getInstalledCapabilities,
  pickDocumentAttachment,
  pickImageAttachment,
  quitToHome,
  resolveContactMatches,
} from './src/actions';
import {
  ApiError,
  ChatMode,
  ChatResponse,
  ChatSessionSummary,
  MemorySavedInfo,
  SourceCitation,
  WebSearchMode,
  checkHealth,
  clearRemoteSession,
  deleteMemory,
  deleteSessionRemote,
  fetchChatHistory,
  fetchSessions,
  sendChat,
  streamChat,
  updateSessionMeta,
} from './src/api';
import {ArtifactModal, ArtifactPayload} from './src/components/ArtifactModal';
import {FormattedMessageText} from './src/components/FormattedText';
import {HistoryDrawer} from './src/components/HistoryDrawer';
import {
  AlertCircleIcon,
  AlfredLogo,
  BulbCardIcon,
  ChatCardIcon,
  CheckCircleIcon,
  ChevronDownIcon,
  CloseXIcon,
  CopyIcon,
  DocumentCardIcon,
  GlobeIcon,
  MenuHamburgerIcon,
  MicIcon,
  MusicNoteCardIcon,
  NewChatBubbleIcon,
  PlusIcon,
  RefreshIcon,
  SendArrowIcon,
  SettingsGearIcon,
  ShareIcon,
  StopSquareIcon,
  VolumeIcon,
  WaveformIcon,
} from './src/components/Icons';
import {SettingsModal} from './src/components/SettingsModal';
import {SplashOverlay} from './src/components/SplashOverlay';
import {TypingDots} from './src/components/TypingDots';
import {VoiceCallOverlay, VoiceCallPhase} from './src/components/VoiceCallOverlay';
import {
  DEFAULT_BASE_URL,
  SpeechRateOption,
  ThemeMode,
  VoicePreferenceMap,
  VoiceSource,
  VoiceTone,
  clearCachedMessages,
  clearSessionId,
  loadBaseUrl,
  loadCachedMessages,
  loadCachedSessions,
  loadChatMode,
  loadLanguage,
  loadSessionId,
  loadSpeechRate,
  loadThemeMode,
  loadToken,
  loadVoiceMap,
  loadVoiceSource,
  loadVoiceTone,
  loadWakePhraseEnabled,
  loadWebSearchMode,
  saveBaseUrl,
  saveCachedMessages,
  saveCachedSessions,
  saveChatMode,
  saveLanguage,
  saveSessionId,
  saveSpeechRate,
  saveThemeMode,
  saveToken,
  saveVoiceMap,
  saveVoiceSource,
  saveVoiceTone,
  saveWakePhraseEnabled,
  saveWebSearchMode,
} from './src/storage';
import {getTheme} from './src/theme';
import {
  AppLanguage,
  destroyVoice,
  ensureMicPermission,
  friendlySpeechError,
  initVoiceHandlers,
  isQuitCommand,
  parseWakePhrase,
  speakNatural,
  startListening,
  stopListening,
  stopSpeaking,
  subscribeTtsLifecycle,
} from './src/voice';

interface PendingConfirmCard {
  action: AlfredAction;
  summary: string;
  contactCandidates?: ContactMatch[];
  resolvedState: 'pending' | 'confirmed' | 'cancelled';
}

interface Message {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  pending?: boolean;
  error?: boolean;
  retryPrompt?: string;
  actionFeedback?: ActionExecutionResult;
  confirmCard?: PendingConfirmCard;
  attachments?: Array<{kind: 'image' | 'document'; name: string; previewBase64?: string}>;
  sources?: SourceCitation[];
  thinking?: string | null;
  thinkingSeconds?: number | null;
  memorySaved?: MemorySavedInfo | null;
}

const MODE_OPTIONS: Array<{id: ChatMode; label: string; desc: string}> = [
  {id: 'auto', label: 'Auto', desc: 'Balanced everyday responses'},
  {id: 'fast', label: 'Fast', desc: 'Snappy, concise replies'},
  {id: 'deep', label: 'Deep', desc: 'Extended reasoning & step summaries'},
];

const QUICK_PROMPTS = [
  {
    label: 'Analyze website + prompt',
    prefix:
      'Analyze this website in simple English (sections, design, colors, UX, features) and write a full copy-ready AI build prompt so we can build a similar site:\n\nhttps://',
  },
  {label: 'Summarize', prefix: 'Summarize this clearly with key bullet points:\n\n'},
  {label: 'Translate to Tamil', prefix: 'Translate naturally into Tamil:\n\n'},
  {label: 'Explain step-by-step', prefix: 'Explain this step-by-step for clarity:\n\n'},
  {label: 'Fix & polish', prefix: 'Fix grammar and make this cleaner without changing meaning:\n\n'},
];

type ConnState = 'checking' | 'online' | 'offline';
type VoiceMode = 'idle' | 'ptt' | 'wake' | 'call';

function timeGreeting(): string {
  const hr = new Date().getHours();
  if (hr < 12) return 'Good morning';
  if (hr < 17) return 'Good afternoon';
  return 'Good evening';
}

const STARTER_CARDS = [
  {
    id: 'analyze',
    title: 'Analyze a topic',
    prompt: 'Compare SQL and NoSQL databases with real examples',
    kind: 'doc' as const,
  },
  {
    id: 'brainstorm',
    title: 'Brainstorm ideas',
    prompt: 'Help me brainstorm practical backend project ideas in Python',
    kind: 'bulb' as const,
  },
  {
    id: 'music',
    title: 'Play a song',
    prompt: 'Play a song',
    kind: 'music' as const,
  },
  {
    id: 'explain',
    title: 'Explain a concept',
    prompt: 'Explain black holes clearly for a beginner',
    kind: 'chat' as const,
  },
];

function AlfredChatScreen() {
  const insets = useSafeAreaInsets();
  const rootRef = useRef<React.ComponentRef<typeof View>>(null);
  const rootBottomRef = useRef(0);
  const [keyboardOffset, setKeyboardOffset] = useState(0);

  const [showSplash, setShowSplash] = useState(true);
  const [themeMode, setThemeMode] = useState<ThemeMode>('dark');
  const colors = getTheme(themeMode);

  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [conn, setConn] = useState<ConnState>('checking');
  const [baseUrl, setBaseUrl] = useState(DEFAULT_BASE_URL);
  const [token, setToken] = useState('');
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [sessions, setSessions] = useState<ChatSessionSummary[]>([]);
  const [loadingSessions, setLoadingSessions] = useState(false);
  const [sessionSearch, setSessionSearch] = useState('');
  const [temporaryMode, setTemporaryMode] = useState(false);
  const [chatMode, setChatMode] = useState<ChatMode>('auto');
  const [webSearchMode, setWebSearchMode] = useState<WebSearchMode>('auto');
  const [modeMenuOpen, setModeMenuOpen] = useState(false);
  const [toolsSheetOpen, setToolsSheetOpen] = useState(false);
  const [attachments, setAttachments] = useState<PickedAttachment[]>([]);
  const [activeArtifact, setActiveArtifact] = useState<ArtifactPayload | null>(null);
  const [expandedThinkingIds, setExpandedThinkingIds] = useState<Record<string, boolean>>({});
  const [editingMsg, setEditingMsg] = useState<{id: string; text: string} | null>(null);
  const [showScrollBottom, setShowScrollBottom] = useState(false);

  const [language, setLanguage] = useState<AppLanguage>('en');
  const [voiceSource, setVoiceSource] = useState<VoiceSource>('aura');
  const [voiceMap, setVoiceMap] = useState<VoicePreferenceMap>({});
  const [voiceTone, setVoiceTone] = useState<VoiceTone>('deep');
  const [speechRate, setSpeechRate] = useState<SpeechRateOption>(1.0);
  const [wakePhraseEnabled, setWakePhraseEnabled] = useState(false);

  const [installedApps, setInstalledApps] = useState<string[]>([]);
  const [voiceMode, setVoiceMode] = useState<VoiceMode>('idle');
  const [partialText, setPartialText] = useState('');
  const [speakingMsgId, setSpeakingMsgId] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [toastText, setToastText] = useState<string | null>(null);

  const [callOpen, setCallOpen] = useState(false);
  const [callPhase, setCallPhase] = useState<VoiceCallPhase>('paused');
  const [callMuted, setCallMuted] = useState(false);
  const [callLastUser, setCallLastUser] = useState('');
  const [callLastReply, setCallLastReply] = useState('');
  const [callStatusNote, setCallStatusNote] = useState('');

  const langRef = useRef<AppLanguage>('en');
  const baseUrlRef = useRef(DEFAULT_BASE_URL);
  const tokenRef = useRef('');
  const sessionIdRef = useRef<string | null>(null);
  const temporaryModeRef = useRef(false);
  const chatModeRef = useRef<ChatMode>('auto');
  const webSearchRef = useRef<WebSearchMode>('auto');
  const messagesRef = useRef<Message[]>([]);
  const abortControllerRef = useRef<AbortController | null>(null);
  const isNearBottomRef = useRef(true);
  const voiceSourceRef = useRef<VoiceSource>('aura');
  const voiceMapRef = useRef<VoicePreferenceMap>({});
  const voiceToneRef = useRef<VoiceTone>('deep');
  const speechRateRef = useRef<SpeechRateOption>(1.0);
  const wakeEnabledRef = useRef(false);
  const installedAppsRef = useRef<string[]>([]);
  const voiceModeRef = useRef<VoiceMode>('idle');
  const sendingRef = useRef(false);
  const callOpenRef = useRef(false);
  const callMutedRef = useRef(false);
  const callPhaseRef = useRef<VoiceCallPhase>('paused');

  const loopTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const toastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const listRef = useRef<FlatList<Message>>(null);
  const idCounter = useRef(0);
  const nextId = () => `m${++idCounter.current}`;

  const showToast = useCallback((msg: string) => {
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
    setToastText(msg);
    toastTimerRef.current = setTimeout(() => {
      setToastText(null);
    }, 1500);
  }, []);

  const updateVoiceMode = useCallback((next: VoiceMode) => {
    voiceModeRef.current = next;
    setVoiceMode(next);
  }, []);

  const updateCallPhase = useCallback((next: VoiceCallPhase) => {
    callPhaseRef.current = next;
    setCallPhase(next);
  }, []);

  const clearLoopTimer = useCallback(() => {
    if (loopTimerRef.current) {
      clearTimeout(loopTimerRef.current);
      loopTimerRef.current = null;
    }
  }, []);

  useEffect(() => {
    messagesRef.current = messages;
  }, [messages]);

  const scrollToLatest = useCallback((animated = true, force = false) => {
    if (!force && !isNearBottomRef.current) return;
    setTimeout(() => {
      listRef.current?.scrollToEnd({animated});
    }, 60);
  }, []);

  const refreshSessions = useCallback(
    async (
      queryStr = '',
      url: string = baseUrlRef.current,
      tok: string = tokenRef.current,
    ) => {
      setLoadingSessions(true);
      try {
        const list = await fetchSessions(url, queryStr, tok || undefined);
        setSessions(list);
        if (!queryStr.trim() && list.length > 0) {
          saveCachedSessions(list).catch(() => {});
        }
      } catch {
        // fallback handled by local cache
      } finally {
        setLoadingSessions(false);
      }
    },
    [],
  );

  useEffect(() => {
    const showEvent =
      Platform.OS === 'ios' ? 'keyboardWillShow' : 'keyboardDidShow';
    const hideEvent =
      Platform.OS === 'ios' ? 'keyboardWillHide' : 'keyboardDidHide';

    const showSub = Keyboard.addListener(showEvent, e => {
      const keyboardTopY = e.endCoordinates.screenY;
      const node = rootRef.current as
        | {
            measureInWindow?: (
              cb: (x: number, y: number, w: number, h: number) => void,
            ) => void;
          }
        | null;
      if (node && typeof node.measureInWindow === 'function') {
        node.measureInWindow((_x: number, y: number, _w: number, h: number) => {
          const rootBottom = y + h;
          const overlap = Math.max(0, rootBottom - keyboardTopY);
          setKeyboardOffset(overlap > 0 ? overlap : e.endCoordinates.height);
          scrollToLatest(true);
        });
      } else if (rootBottomRef.current > 0) {
        const overlap = Math.max(0, rootBottomRef.current - keyboardTopY);
        setKeyboardOffset(overlap > 0 ? overlap : e.endCoordinates.height);
        scrollToLatest(true);
      } else {
        setKeyboardOffset(e.endCoordinates.height);
        scrollToLatest(true);
      }
    });

    const hideSub = Keyboard.addListener(hideEvent, () => {
      setKeyboardOffset(0);
    });

    return () => {
      showSub.remove();
      hideSub.remove();
    };
  }, [scrollToLatest]);

  const refreshHealth = useCallback(
    async (
      url: string = baseUrlRef.current,
      tok: string = tokenRef.current,
    ) => {
      setConn('checking');
      try {
        await checkHealth(url, tok);
        setConn('online');
      } catch {
        setConn('offline');
      }
    },
    [],
  );

  const armWakeListener = useCallback(async () => {
    if (
      !wakeEnabledRef.current ||
      callOpenRef.current ||
      sendingRef.current ||
      voiceModeRef.current === 'ptt'
    ) {
      return;
    }
    const ok = await ensureMicPermission();
    if (!ok) return;
    if (callOpenRef.current || sendingRef.current) return;
    updateVoiceMode('wake');
    try {
      await startListening(langRef.current);
    } catch {
      updateVoiceMode('idle');
    }
  }, [updateVoiceMode]);

  const performQuitToHome = useCallback(async () => {
    clearLoopTimer();
    callOpenRef.current = false;
    setCallOpen(false);
    updateCallPhase('paused');
    updateVoiceMode('idle');
    setPartialText('');
    setSpeakingMsgId(null);
    await stopListening();
    await stopSpeaking();
    await quitToHome();
  }, [clearLoopTimer, updateCallPhase, updateVoiceMode]);

  const handleActionDispatch = useCallback(
    async (assistantMsgId: string, action?: AlfredAction | null) => {
      if (!action) return;

      if (action.type === 'set_reminder') {
        setMessages(prev =>
          prev.map(m =>
            m.id === assistantMsgId
              ? {
                  ...m,
                  confirmCard: {
                    action,
                    summary: formatActionSummary(action),
                    resolvedState: 'pending',
                  },
                }
              : m,
          ),
        );
        scrollToLatest(true);
        return;
      }

      if (action.type === 'dial_phone') {
        let matches: ContactMatch[] = [];
        if (!action.phone_number && action.contact_name) {
          const resolved = await resolveContactMatches(action.contact_name);
          if (resolved.permissionDenied) {
            setMessages(prev =>
              prev.map(m =>
                m.id === assistantMsgId
                  ? {
                      ...m,
                      actionFeedback: {
                        ok: false,
                        status: 'permission_denied',
                        message:
                          'Contacts permission denied. Provide the number directly or allow Contacts in Settings.',
                      },
                    }
                  : m,
              ),
            );
            return;
          }
          matches = resolved.matches;
          if (matches.length === 0) {
            setMessages(prev =>
              prev.map(m =>
                m.id === assistantMsgId
                  ? {
                      ...m,
                      actionFeedback: {
                        ok: false,
                        status: 'contact_not_found',
                        message: `Couldn't find "${action.contact_name}" in contacts.`,
                      },
                    }
                  : m,
              ),
            );
            return;
          }
        }

        const resolvedAction =
          matches.length === 1
            ? {
                ...action,
                phone_number: matches[0].number,
                contact_name: matches[0].name,
              }
            : action;

        setMessages(prev =>
          prev.map(m =>
            m.id === assistantMsgId
              ? {
                  ...m,
                  confirmCard: {
                    action: resolvedAction,
                    summary: formatActionSummary(resolvedAction),
                    contactCandidates: matches.length > 1 ? matches : undefined,
                    resolvedState: 'pending',
                  },
                }
              : m,
          ),
        );
        scrollToLatest(true);
        return;
      }

      const execRes = await executeAlfredAction(action);
      setMessages(prev =>
        prev.map(m =>
          m.id === assistantMsgId ? {...m, actionFeedback: execRes} : m,
        ),
      );
      scrollToLatest(true);
    },
    [scrollToLatest],
  );

  const speakMessage = useCallback(async (text: string, msgId: string) => {
    if (!text.trim()) return {completed: false};
    setSpeakingMsgId(msgId);
    try {
      return await speakNatural(text, langRef.current, {
        baseUrl: baseUrlRef.current,
        token: tokenRef.current || undefined,
        voiceSource: voiceSourceRef.current,
        preferredVoiceId: voiceMapRef.current[langRef.current],
        voiceTone: voiceToneRef.current,
        speechRate: speechRateRef.current,
        allowRemoteTts: voiceSourceRef.current === 'aura',
      });
    } finally {
      setSpeakingMsgId(prev => (prev === msgId ? null : prev));
    }
  }, []);

  const executeChatTurn = useCallback(
    async (
      rawText: string,
      options: {
        speakReply: boolean;
        fromVoiceCall?: boolean;
        regenerate?: boolean;
        replaceFromIndex?: number;
        overrideAttachments?: PickedAttachment[];
      },
    ) => {
      const activeAtts = options.overrideAttachments ?? attachments;
      const text =
        rawText.trim() ||
        (activeAtts.length > 0 ? 'Analyze what I attached.' : '');
      if (!text || sendingRef.current) return;

      if (isQuitCommand(text)) {
        await performQuitToHome();
        return;
      }

      await stopSpeaking();
      setSpeakingMsgId(null);

      if (options.fromVoiceCall) {
        setCallLastUser(text);
        setCallStatusNote('');
        updateCallPhase('thinking');
      } else {
        setInput('');
        if (!options.overrideAttachments) {
          setAttachments([]);
        }
      }
      setPartialText('');

      const priorMessages =
        typeof options.replaceFromIndex === 'number'
          ? messagesRef.current.slice(0, options.replaceFromIndex)
          : messagesRef.current;

      const userMsg: Message = {
        id: nextId(),
        role: 'user',
        text,
        attachments:
          activeAtts.length > 0
            ? activeAtts.map(a => ({
                kind: a.kind,
                name: a.name,
                previewBase64: a.kind === 'image' ? a.dataBase64 : undefined,
              }))
            : undefined,
      };
      const pendingMsgId = nextId();
      const pendingMsg: Message = {
        id: pendingMsgId,
        role: 'assistant',
        text: '',
        pending: true,
      };

      setMessages([...priorMessages, userMsg, pendingMsg]);
      isNearBottomRef.current = true;
      setShowScrollBottom(false);
      scrollToLatest(true, true);

      const controller = new AbortController();
      abortControllerRef.current = controller;
      sendingRef.current = true;
      setSending(true);

      const clientContext = {
        installed_apps: installedAppsRef.current,
        device_model: Platform.OS,
      };
      const effectiveMode: ChatMode = options.fromVoiceCall
        ? 'fast'
        : chatModeRef.current;
      const isTemporary = temporaryModeRef.current;
      const clientHistory = isTemporary
        ? priorMessages
            .filter(m => !m.error && m.text.trim().length > 0)
            .slice(-12)
            .map(m => ({role: m.role, content: m.text}))
        : undefined;

      try {
        let res: ChatResponse;
        const activeUrl = baseUrlRef.current;
        const activeToken = tokenRef.current || undefined;
        const activeSession = isTemporary ? null : sessionIdRef.current;

        try {
          res = await streamChat(activeUrl, text, activeSession, {
            token: activeToken,
            language: langRef.current,
            clientContext,
            mode: effectiveMode,
            webSearch: webSearchRef.current,
            temporary: isTemporary,
            regenerate: Boolean(options.regenerate),
            attachments: activeAtts.length > 0 ? activeAtts : undefined,
            clientHistory,
            signal: controller.signal,
            onToken: delta => {
              setMessages(prev =>
                prev.map(m =>
                  m.id === pendingMsgId ? {...m, text: m.text + delta} : m,
                ),
              );
              scrollToLatest(false);
            },
          });
        } catch (streamErr) {
          if (streamErr instanceof ApiError && streamErr.aborted) {
            throw streamErr;
          }
          if (streamErr instanceof ApiError && streamErr.status) {
            throw streamErr;
          }
          res = await sendChat(
            activeUrl,
            text,
            activeSession,
            activeToken,
            langRef.current,
            clientContext,
            120000,
            {
              mode: effectiveMode,
              webSearch: webSearchRef.current,
              temporary: isTemporary,
              regenerate: Boolean(options.regenerate),
              attachments: activeAtts.length > 0 ? activeAtts : undefined,
              clientHistory,
            },
          );
        }

        if (!isTemporary && res.session_id) {
          sessionIdRef.current = res.session_id;
          setSessionId(res.session_id);
          await saveSessionId(res.session_id);
        }
        setConn('online');

        const finalReply = res.reply || 'Done.';
        setMessages(prev =>
          prev.map(m =>
            m.id === pendingMsgId
              ? {
                  id: m.id,
                  role: 'assistant' as const,
                  text: finalReply,
                  sources: res.sources && res.sources.length > 0 ? res.sources : undefined,
                  thinking: res.thinking || null,
                  thinkingSeconds: res.thinking_seconds ?? null,
                  memorySaved: res.memory_saved ?? null,
                }
              : m,
          ),
        );
        scrollToLatest(true);
        await handleActionDispatch(pendingMsgId, res.action);
        if (!isTemporary) {
          refreshSessions(sessionSearch);
        }

        if (options.fromVoiceCall) {
          setCallLastReply(finalReply);
          if (callOpenRef.current) {
            updateCallPhase('speaking');
            const speechRes = await speakMessage(finalReply, pendingMsgId);
            if (
              callOpenRef.current &&
              !callMutedRef.current &&
              speechRes.completed
            ) {
              clearLoopTimer();
              loopTimerRef.current = setTimeout(async () => {
                if (!callOpenRef.current || callMutedRef.current) return;
                updateCallPhase('listening');
                updateVoiceMode('call');
                try {
                  await startListening(langRef.current);
                } catch {
                  updateCallPhase('paused');
                  setCallStatusNote('Tap the orb to resume speaking.');
                }
              }, 300);
            }
          }
        } else if (options.speakReply) {
          await speakMessage(finalReply, pendingMsgId);
          if (wakeEnabledRef.current) {
            clearLoopTimer();
            loopTimerRef.current = setTimeout(() => {
              armWakeListener();
            }, 350);
          }
        }
      } catch (err) {
        if (err instanceof ApiError && err.aborted) {
          setMessages(prev =>
            prev.map(m =>
              m.id === pendingMsgId
                ? {
                    ...m,
                    pending: false,
                    text: m.text.trim() ? m.text : 'Response stopped.',
                  }
                : m,
            ),
          );
          if (options.fromVoiceCall && callOpenRef.current) {
            updateCallPhase('paused');
          }
          return;
        }
        const detail =
          err instanceof ApiError
            ? err.message
            : 'Unable to reach Alfred server. Check your internet connection and try again.';
        if (!(err instanceof ApiError && err.status === 401)) {
          setConn('offline');
        }
        setMessages(prev =>
          prev.map(m =>
            m.id === pendingMsgId
              ? {
                  id: m.id,
                  role: 'assistant' as const,
                  text: detail,
                  error: true,
                  retryPrompt: text,
                }
              : m,
          ),
        );
        if (options.fromVoiceCall && callOpenRef.current) {
          setCallStatusNote(detail);
          updateCallPhase('paused');
        }
      } finally {
        abortControllerRef.current = null;
        sendingRef.current = false;
        setSending(false);
      }
    },
    [
      armWakeListener,
      attachments,
      clearLoopTimer,
      handleActionDispatch,
      performQuitToHome,
      refreshSessions,
      scrollToLatest,
      sessionSearch,
      speakMessage,
      updateCallPhase,
      updateVoiceMode,
    ],
  );

  const handleStopGenerating = useCallback(() => {
    abortControllerRef.current?.abort();
  }, []);

  const onSpeechResultRef = useRef<(spoken: string) => void>(() => {});
  onSpeechResultRef.current = (spoken: string) => {
    const trimmed = spoken.trim();
    if (!trimmed) return;

    if (isQuitCommand(trimmed)) {
      performQuitToHome();
      return;
    }

    const mode = voiceModeRef.current;
    if (mode === 'call' && callOpenRef.current) {
      updateVoiceMode('idle');
      executeChatTurn(trimmed, {speakReply: true, fromVoiceCall: true});
      return;
    }

    if (mode === 'ptt') {
      updateVoiceMode('idle');
      executeChatTurn(trimmed, {speakReply: true, fromVoiceCall: false});
      return;
    }

    if (mode === 'wake') {
      const wake = parseWakePhrase(trimmed);
      if (wake.matched) {
        updateVoiceMode('idle');
        if (wake.prompt) {
          executeChatTurn(wake.prompt, {speakReply: true, fromVoiceCall: false});
        } else {
          openVoiceCall();
        }
      } else {
        clearLoopTimer();
        loopTimerRef.current = setTimeout(() => {
          armWakeListener();
        }, 450);
      }
    }
  };

  const openVoiceCall = useCallback(async () => {
    clearLoopTimer();
    const ok = await ensureMicPermission();
    if (!ok) {
      setMessages(prev => [
        ...prev,
        {
          id: nextId(),
          role: 'assistant',
          text: 'Microphone permission is needed for Voice Call.',
          error: true,
        },
      ]);
      return;
    }
    await stopListening();
    await stopSpeaking();
    setSpeakingMsgId(null);
    setPartialText('');
    setCallStatusNote('');
    callMutedRef.current = false;
    setCallMuted(false);
    callOpenRef.current = true;
    setCallOpen(true);
    updateCallPhase('listening');
    updateVoiceMode('call');
    try {
      await startListening(langRef.current);
    } catch {
      updateCallPhase('paused');
      setCallStatusNote('Tap the orb to start talking.');
    }
  }, [clearLoopTimer, updateCallPhase, updateVoiceMode]);

  const closeVoiceCall = useCallback(async () => {
    clearLoopTimer();
    callOpenRef.current = false;
    setCallOpen(false);
    updateCallPhase('paused');
    updateVoiceMode('idle');
    setPartialText('');
    await stopListening();
    await stopSpeaking();
    setSpeakingMsgId(null);
    if (wakeEnabledRef.current) {
      loopTimerRef.current = setTimeout(() => {
        armWakeListener();
      }, 450);
    }
  }, [armWakeListener, clearLoopTimer, updateCallPhase, updateVoiceMode]);

  const handleToggleCallMute = useCallback(async () => {
    const nextMuted = !callMutedRef.current;
    callMutedRef.current = nextMuted;
    setCallMuted(nextMuted);
    clearLoopTimer();
    if (nextMuted) {
      updateVoiceMode('idle');
      await stopListening();
      await stopSpeaking();
      updateCallPhase('paused');
    } else if (callOpenRef.current && !sendingRef.current) {
      setCallStatusNote('');
      updateCallPhase('listening');
      updateVoiceMode('call');
      try {
        await startListening(langRef.current);
      } catch {
        updateCallPhase('paused');
      }
    }
  }, [clearLoopTimer, updateCallPhase, updateVoiceMode]);

  const handleCallOrbTap = useCallback(async () => {
    if (!callOpenRef.current || sendingRef.current) return;
    clearLoopTimer();
    await stopSpeaking();
    setSpeakingMsgId(null);
    if (callMutedRef.current) {
      callMutedRef.current = false;
      setCallMuted(false);
    }
    setCallStatusNote('');
    updateCallPhase('listening');
    updateVoiceMode('call');
    try {
      await stopListening();
      await startListening(langRef.current);
    } catch {
      updateCallPhase('paused');
      setCallStatusNote('Could not start microphone.');
    }
  }, [clearLoopTimer, updateCallPhase, updateVoiceMode]);

  useEffect(() => {
    (async () => {
      const [
        savedUrl,
        savedToken,
        savedSession,
        savedLang,
        savedTheme,
        savedSource,
        savedVoiceMap,
        savedVoiceTone,
        savedSpeechRate,
        savedWake,
        caps,
        savedMode,
        savedWebSearch,
        cachedSessList,
      ] = await Promise.all([
        loadBaseUrl(),
        loadToken(),
        loadSessionId(),
        loadLanguage(),
        loadThemeMode(),
        loadVoiceSource(),
        loadVoiceMap(),
        loadVoiceTone(),
        loadSpeechRate(),
        loadWakePhraseEnabled(),
        getInstalledCapabilities(),
        loadChatMode(),
        loadWebSearchMode(),
        loadCachedSessions(),
      ]);

      const appLang: AppLanguage =
        savedLang === 'ta' || savedLang === 'hi' ? savedLang : 'en';
      langRef.current = appLang;
      baseUrlRef.current = savedUrl;
      tokenRef.current = savedToken;
      sessionIdRef.current = savedSession;
      chatModeRef.current = savedMode;
      webSearchRef.current = savedWebSearch;
      voiceSourceRef.current = savedSource;
      voiceMapRef.current = savedVoiceMap;
      voiceToneRef.current = savedVoiceTone;
      speechRateRef.current = savedSpeechRate;
      wakeEnabledRef.current = savedWake;
      installedAppsRef.current = caps;

      setBaseUrl(savedUrl);
      setToken(savedToken);
      setSessionId(savedSession);
      setLanguage(appLang);
      setThemeMode(savedTheme);
      setChatMode(savedMode);
      setWebSearchMode(savedWebSearch);
      setVoiceSource(savedSource);
      setVoiceMap(savedVoiceMap);
      setVoiceTone(savedVoiceTone);
      setSpeechRate(savedSpeechRate);
      setWakePhraseEnabled(savedWake);
      setInstalledApps(caps);
      if (cachedSessList.length > 0) {
        setSessions(
          cachedSessList.map(s => ({
            session_id: s.session_id,
            title: s.title,
            pinned: Boolean(s.pinned),
            mode: s.mode || 'auto',
            created_at: s.updated_at,
            updated_at: s.updated_at,
            message_count: 0,
            preview: s.preview || '',
          })),
        );
      }

      if (savedSession) {
        const cached = await loadCachedMessages(savedSession);
        if (cached.length > 0) {
          setMessages(prev => (prev.length === 0 ? cached : prev));
        }
        fetchChatHistory(savedUrl, savedSession, savedToken)
          .then(remote => {
            if (remote.length > 0 && !sendingRef.current) {
              const restored: Message[] = remote.map((r, idx) => ({
                id: `hist-${r.id ?? idx}`,
                role: r.role,
                text: r.content,
              }));
              setMessages(restored);
              saveCachedMessages(savedSession, restored);
            }
          })
          .catch(() => {});
      }

      refreshHealth(savedUrl, savedToken);
      if (savedWake) {
        armWakeListener();
      }
    })();

    initVoiceHandlers({
      onPartial: txt => setPartialText(txt),
      onResults: txt => onSpeechResultRef.current(txt),
      onEnd: () => {
        if (voiceModeRef.current === 'ptt') {
          updateVoiceMode('idle');
        }
      },
      onError: errMsg => {
        const mode = voiceModeRef.current;
        if (mode === 'ptt') {
          updateVoiceMode('idle');
          showToast(friendlySpeechError(errMsg));
          return;
        }
        if (mode === 'call' && callOpenRef.current && !callMutedRef.current) {
          const isTimeoutOrNoMatch = /no match|no speech|7|6|busy/i.test(errMsg);
          if (isTimeoutOrNoMatch && callPhaseRef.current === 'listening') {
            clearLoopTimer();
            loopTimerRef.current = setTimeout(async () => {
              if (
                !callOpenRef.current ||
                callMutedRef.current ||
                callPhaseRef.current !== 'listening'
              ) {
                return;
              }
              try {
                await startListening(langRef.current);
              } catch {
                updateCallPhase('paused');
              }
            }, 450);
          } else {
            updateCallPhase('paused');
            setCallStatusNote(friendlySpeechError(errMsg));
          }
          return;
        }
        if (mode === 'wake' && wakeEnabledRef.current) {
          clearLoopTimer();
          loopTimerRef.current = setTimeout(() => {
            armWakeListener();
          }, 700);
        }
      },
    });

    const unsubTts = subscribeTtsLifecycle({onDone: () => {}});

    const appStateSub = AppState.addEventListener('change', state => {
      if (state !== 'active') {
        clearLoopTimer();
        if (voiceModeRef.current !== 'idle') {
          updateVoiceMode('idle');
          stopListening();
        }
      } else {
        refreshHealth();
        if (wakeEnabledRef.current && !callOpenRef.current) {
          armWakeListener();
        }
      }
    });

    return () => {
      clearLoopTimer();
      if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
      unsubTts();
      appStateSub.remove();
      stopSpeaking();
      destroyVoice();
    };
  }, [armWakeListener, clearLoopTimer, refreshHealth, showToast, updateCallPhase, updateVoiceMode]);

  useEffect(() => {
    if (!sessionId || temporaryMode) return;
    const completed = messages.filter(
      m => !m.pending && !m.error && m.text.trim().length > 0,
    );
    if (completed.length > 0) {
      saveCachedMessages(
        sessionId,
        completed.map(m => ({id: m.id, role: m.role, text: m.text})),
      );
    }
  }, [messages, sessionId, temporaryMode]);

  const togglePttMic = async () => {
    clearLoopTimer();
    if (voiceModeRef.current === 'ptt') {
      updateVoiceMode('idle');
      await stopListening();
      return;
    }
    const ok = await ensureMicPermission();
    if (!ok) {
      setMessages(prev => [
        ...prev,
        {
          id: nextId(),
          role: 'assistant',
          text: 'Microphone permission was denied. Allow mic in Android Settings to use voice.',
          error: true,
        },
      ]);
      return;
    }
    await stopSpeaking();
    setSpeakingMsgId(null);
    await stopListening();
    setPartialText('');
    updateVoiceMode('ptt');
    try {
      await startListening(langRef.current);
    } catch {
      updateVoiceMode('idle');
    }
  };

  const handleConfirmAction = async (msgId: string, chosenAction: AlfredAction) => {
    const res =
      chosenAction.type === 'dial_phone' && chosenAction.phone_number
        ? await executeDialNumber(chosenAction.phone_number)
        : await executeAlfredAction(chosenAction);
    setMessages(prev =>
      prev.map(m => {
        if (m.id !== msgId) return m;
        return {
          ...m,
          confirmCard: m.confirmCard
            ? {...m.confirmCard, resolvedState: 'confirmed'}
            : undefined,
          actionFeedback: res,
        };
      }),
    );
  };

  const handleCancelConfirm = (msgId: string) => {
    setMessages(prev =>
      prev.map(m =>
        m.id === msgId && m.confirmCard
          ? {...m, confirmCard: {...m.confirmCard, resolvedState: 'cancelled'}}
          : m,
      ),
    );
  };

  const handleCopyMessage = async (msgId: string, text: string) => {
    const ok = await copyTextToClipboard(text);
    if (ok) {
      setCopiedId(msgId);
      setTimeout(() => {
        setCopiedId(prev => (prev === msgId ? null : prev));
      }, 1500);
    }
  };

  const handleNewChat = async () => {
    Keyboard.dismiss();
    clearLoopTimer();
    abortControllerRef.current?.abort();
    await stopSpeaking();
    setSpeakingMsgId(null);
    setInput('');
    setAttachments([]);
    setPartialText('');
    setCallLastUser('');
    setCallLastReply('');
    setCallStatusNote('');
    setMessages([]);
    temporaryModeRef.current = false;
    setTemporaryMode(false);
    sessionIdRef.current = null;
    setSessionId(null);
    await clearSessionId();
    refreshHealth();
    showToast('New chat');
  };

  const handleClearCurrentChat = async () => {
    const oldSession = sessionIdRef.current;
    await handleNewChat();
    if (oldSession) {
      await clearCachedMessages(oldSession);
      await clearRemoteSession(
        baseUrlRef.current,
        oldSession,
        tokenRef.current || undefined,
      );
      refreshSessions(sessionSearch);
    }
  };

  const handleToggleTemporary = async () => {
    const nextTemp = !temporaryModeRef.current;
    Keyboard.dismiss();
    abortControllerRef.current?.abort();
    await stopSpeaking();
    setSpeakingMsgId(null);
    setInput('');
    setAttachments([]);
    setMessages([]);
    temporaryModeRef.current = nextTemp;
    setTemporaryMode(nextTemp);
    if (nextTemp) {
      sessionIdRef.current = null;
      setSessionId(null);
      showToast('Private chat (not saved)');
    } else {
      sessionIdRef.current = null;
      setSessionId(null);
      await clearSessionId();
      showToast('Standard chat');
    }
  };

  const handleSelectSession = async (targetSessionId: string) => {
    if (!targetSessionId || sendingRef.current) return;
    await stopSpeaking();
    setSpeakingMsgId(null);
    temporaryModeRef.current = false;
    setTemporaryMode(false);
    sessionIdRef.current = targetSessionId;
    setSessionId(targetSessionId);
    await saveSessionId(targetSessionId);
    setAttachments([]);
    setInput('');

    const cached = await loadCachedMessages(targetSessionId);
    if (cached.length > 0) {
      setMessages(cached);
    } else {
      setMessages([]);
    }

    try {
      const remote = await fetchChatHistory(
        baseUrlRef.current,
        targetSessionId,
        tokenRef.current || undefined,
      );
      if (remote.length > 0) {
        const restored: Message[] = remote.map((r, idx) => ({
          id: `hist-${r.id ?? idx}`,
          role: r.role,
          text: r.content,
        }));
        setMessages(restored);
        await saveCachedMessages(targetSessionId, restored);
      }
    } catch {
      // stay on cached messages if offline
    }
    scrollToLatest(false, true);
  };

  const handlePinSession = async (sess: ChatSessionSummary) => {
    try {
      const updated = await updateSessionMeta(
        baseUrlRef.current,
        sess.session_id,
        {pinned: !sess.pinned},
        tokenRef.current || undefined,
      );
      if (updated) {
        refreshSessions(sessionSearch);
      }
    } catch {
      showToast('Could not update pin');
    }
  };

  const handleRenameSession = async (sid: string, newTitle: string) => {
    try {
      await updateSessionMeta(
        baseUrlRef.current,
        sid,
        {title: newTitle},
        tokenRef.current || undefined,
      );
      refreshSessions(sessionSearch);
    } catch {
      showToast('Could not rename chat');
    }
  };

  const handleDeleteSession = async (sid: string) => {
    try {
      await deleteSessionRemote(
        baseUrlRef.current,
        sid,
        tokenRef.current || undefined,
      );
      await clearCachedMessages(sid);
      setSessions(prev => prev.filter(s => s.session_id !== sid));
      if (sessionIdRef.current === sid) {
        await handleNewChat();
      }
      showToast('Conversation deleted');
    } catch {
      showToast('Could not delete chat');
    }
  };

  const handleSelectMode = async (nextMode: ChatMode) => {
    chatModeRef.current = nextMode;
    setChatMode(nextMode);
    setModeMenuOpen(false);
    await saveChatMode(nextMode);
    showToast(`Mode: ${MODE_OPTIONS.find(m => m.id === nextMode)?.label ?? 'Auto'}`);
  };

  const handleCycleWebSearch = async () => {
    const order: WebSearchMode[] = ['auto', 'on', 'off'];
    const idx = order.indexOf(webSearchRef.current);
    const next = order[(idx + 1) % order.length];
    webSearchRef.current = next;
    setWebSearchMode(next);
    await saveWebSearchMode(next);
    showToast(
      next === 'on'
        ? 'Web Search: Always On'
        : next === 'off'
          ? 'Web Search: Off'
          : 'Web Search: Auto',
    );
  };

  const handleRegenerateMessage = async (assistantMsgId: string) => {
    if (sendingRef.current) return;
    const list = messagesRef.current;
    const idx = list.findIndex(m => m.id === assistantMsgId);
    if (idx <= 0) return;
    let userIdx = idx - 1;
    while (userIdx >= 0 && list[userIdx].role !== 'user') {
      userIdx--;
    }
    if (userIdx < 0) return;
    const prompt = list[userIdx].text;
    const isLastTurn = idx >= list.length - 1;
    await executeChatTurn(prompt, {
      speakReply: false,
      regenerate: isLastTurn,
      replaceFromIndex: isLastTurn ? userIdx : undefined,
    });
  };

  const handleShareMessage = async (text: string) => {
    try {
      await Share.share({message: text});
    } catch {
      // cancelled
    }
  };

  const handleUndoMemory = async (msgId: string, memoryId: number) => {
    try {
      await deleteMemory(
        baseUrlRef.current,
        memoryId,
        tokenRef.current || undefined,
      );
      setMessages(prev =>
        prev.map(m => (m.id === msgId ? {...m, memorySaved: null} : m)),
      );
      showToast('Removed saved memory');
    } catch {
      showToast('Could not undo memory');
    }
  };

  const handleSubmitUserEdit = async () => {
    if (!editingMsg || !editingMsg.text.trim() || sendingRef.current) return;
    const list = messagesRef.current;
    const idx = list.findIndex(m => m.id === editingMsg.id);
    const newText = editingMsg.text.trim();
    setEditingMsg(null);
    if (idx >= 0 && idx >= list.length - 2) {
      await executeChatTurn(newText, {
        speakReply: false,
        regenerate: true,
        replaceFromIndex: idx,
      });
    } else {
      await executeChatTurn(newText, {speakReply: false});
    }
  };

  const addPickedAttachment = (item: PickedAttachment | null) => {
    if (!item) return;
    setAttachments(prev => [...prev.slice(-2), item]);
    showToast(`Attached ${item.name}`);
  };

  const handlePickCamera = async () => {
    setToolsSheetOpen(false);
    try {
      addPickedAttachment(await capturePhotoAttachment());
    } catch (err) {
      showToast((err as Error)?.message || 'Camera unavailable');
    }
  };

  const handlePickGallery = async () => {
    setToolsSheetOpen(false);
    try {
      addPickedAttachment(await pickImageAttachment());
    } catch (err) {
      showToast((err as Error)?.message || 'Could not pick image');
    }
  };

  const handlePickDoc = async () => {
    setToolsSheetOpen(false);
    try {
      addPickedAttachment(await pickDocumentAttachment());
    } catch (err) {
      showToast((err as Error)?.message || 'Unsupported document');
    }
  };

  const handleListScroll = (e: NativeSyntheticEvent<NativeScrollEvent>) => {
    const {layoutMeasurement, contentOffset, contentSize} = e.nativeEvent;
    const distFromBottom =
      contentSize.height - (contentOffset.y + layoutMeasurement.height);
    const nearBottom = distFromBottom < 90;
    isNearBottomRef.current = nearBottom;
    setShowScrollBottom(prev => (prev !== !nearBottom ? !nearBottom : prev));
  };

  const handleSaveSettings = async (next: {
    themeMode: ThemeMode;
    language: AppLanguage;
    voiceSource: VoiceSource;
    voiceMap: VoicePreferenceMap;
    voiceTone: VoiceTone;
    speechRate: SpeechRateOption;
    wakePhraseEnabled: boolean;
    baseUrl: string;
    token: string;
  }) => {
    const cleanedUrl = next.baseUrl.replace(/\/+$/, '');
    await Promise.all([
      saveThemeMode(next.themeMode),
      saveLanguage(next.language),
      saveVoiceSource(next.voiceSource),
      saveVoiceMap(next.voiceMap),
      saveVoiceTone(next.voiceTone),
      saveSpeechRate(next.speechRate),
      saveWakePhraseEnabled(next.wakePhraseEnabled),
      saveBaseUrl(cleanedUrl),
      saveToken(next.token),
    ]);

    langRef.current = next.language;
    voiceSourceRef.current = next.voiceSource;
    voiceMapRef.current = next.voiceMap;
    voiceToneRef.current = next.voiceTone;
    speechRateRef.current = next.speechRate;
    wakeEnabledRef.current = next.wakePhraseEnabled;
    baseUrlRef.current = cleanedUrl;
    tokenRef.current = next.token;

    setThemeMode(next.themeMode);
    setLanguage(next.language);
    setVoiceSource(next.voiceSource);
    setVoiceMap(next.voiceMap);
    setVoiceTone(next.voiceTone);
    setSpeechRate(next.speechRate);
    setWakePhraseEnabled(next.wakePhraseEnabled);
    setBaseUrl(cleanedUrl);
    setToken(next.token);

    refreshHealth(cleanedUrl, next.token);
    if (next.wakePhraseEnabled) {
      armWakeListener();
    } else if (voiceModeRef.current === 'wake') {
      updateVoiceMode('idle');
      await stopListening();
    }
  };

  const hasTypedInput = input.trim().length > 0 || attachments.length > 0;
  const headerSubtitle =
    conn === 'offline'
      ? 'Offline'
      : temporaryMode
        ? 'Private Chat · Not saved'
        : 'AI Assistant';

  const renderStarterIcon = (kind: (typeof STARTER_CARDS)[number]['kind']) => {
    switch (kind) {
      case 'doc':
        return <DocumentCardIcon size={18} color={colors.textSecondary} />;
      case 'bulb':
        return <BulbCardIcon size={18} color={colors.textSecondary} />;
      case 'music':
        return <MusicNoteCardIcon size={18} color={colors.textSecondary} />;
      case 'chat':
      default:
        return <ChatCardIcon size={18} color={colors.textSecondary} />;
    }
  };

  const renderMessage = ({item}: {item: Message}) => {
    if (item.role === 'user') {
      return (
        <View style={styles.userRow}>
          {item.attachments && item.attachments.length > 0 ? (
            <View style={styles.userAttStrip}>
              {item.attachments.map((att, idx) =>
                att.kind === 'image' && att.previewBase64 ? (
                  <Image
                    key={`${item.id}-att-${idx}`}
                    source={{uri: `data:image/jpeg;base64,${att.previewBase64}`}}
                    style={[styles.userAttThumb, {borderColor: colors.border}]}
                  />
                ) : (
                  <View
                    key={`${item.id}-att-${idx}`}
                    style={[
                      styles.docBadge,
                      {backgroundColor: colors.card, borderColor: colors.border},
                    ]}>
                    <DocumentCardIcon size={13} color={colors.textSecondary} />
                    <Text
                      numberOfLines={1}
                      style={[styles.docBadgeText, {color: colors.textPrimary}]}>
                      {att.name}
                    </Text>
                  </View>
                ),
              )}
            </View>
          ) : null}
          <Pressable
            onLongPress={() => setEditingMsg({id: item.id, text: item.text})}
            delayLongPress={260}
            style={[
              styles.userBubble,
              {
                backgroundColor: colors.userBubble,
                borderColor: colors.userBubbleBorder,
              },
            ]}>
            <Text
              selectable
              selectionColor={colors.selection}
              style={[styles.userText, {color: colors.userBubbleText}]}>
              {item.text}
            </Text>
          </Pressable>
        </View>
      );
    }

    const isSpeakingThis = speakingMsgId === item.id;
    const thinkingExpanded = Boolean(expandedThinkingIds[item.id]);

    return (
      <View
        style={[
          styles.assistantTurn,
          item.error && {
            backgroundColor: colors.errorBg,
            borderRadius: 16,
            borderWidth: 1,
            borderColor: colors.errorBorder,
            padding: 14,
          },
        ]}>
        <View style={styles.assistantHeader}>
          <AlfredLogo size={20} borderColor={colors.border} />
          <Text style={[styles.assistantLabel, {color: colors.textSecondary}]}>
            Alfred
          </Text>
          {item.thinking || item.thinkingSeconds ? (
            <Pressable
              onPress={() =>
                setExpandedThinkingIds(prev => ({
                  ...prev,
                  [item.id]: !prev[item.id],
                }))
              }
              style={[
                styles.thoughtPill,
                {backgroundColor: colors.card, borderColor: colors.border},
              ]}>
              <Text style={[styles.thoughtPillText, {color: colors.textSecondary}]}>
                {item.thinkingSeconds
                  ? `Thought for ${item.thinkingSeconds.toFixed(1)}s`
                  : 'Reasoning'}{' '}
                {thinkingExpanded ? '▲' : '▼'}
              </Text>
            </Pressable>
          ) : null}
        </View>

        {thinkingExpanded && item.thinking ? (
          <View
            style={[
              styles.thoughtBox,
              {backgroundColor: colors.card, borderColor: colors.border},
            ]}>
            <Text style={[styles.thoughtText, {color: colors.textSecondary}]}>
              {item.thinking}
            </Text>
          </View>
        ) : null}

        {item.pending && !item.text ? (
          <View style={styles.thinkingWrap}>
            <TypingDots colors={colors} />
          </View>
        ) : (
          <FormattedMessageText
            text={item.text}
            colors={colors}
            textStyle={item.error ? {color: colors.error} : undefined}
            onOpenArtifact={art => setActiveArtifact(art)}
            onCopied={() => showToast('Code copied')}
          />
        )}

        {item.sources && item.sources.length > 0 ? (
          <ScrollView
            horizontal
            showsHorizontalScrollIndicator={false}
            contentContainerStyle={styles.sourcesRow}>
            {item.sources.map((src, sIdx) => (
              <Pressable
                key={`${item.id}-src-${sIdx}`}
                onPress={() => Linking.openURL(src.url).catch(() => {})}
                style={[
                  styles.sourceChip,
                  {backgroundColor: colors.card, borderColor: colors.border},
                ]}>
                <GlobeIcon size={12} color={colors.textSecondary} />
                <Text
                  numberOfLines={1}
                  style={[styles.sourceChipText, {color: colors.textPrimary}]}>
                  {src.domain || src.title}
                </Text>
              </Pressable>
            ))}
          </ScrollView>
        ) : null}

        {item.memorySaved ? (
          <View
            style={[
              styles.memoryChip,
              {backgroundColor: colors.card, borderColor: colors.border},
            ]}>
            <Text style={[styles.memoryChipText, {color: colors.textSecondary}]}>
              Saved to memory: &quot;{item.memorySaved.fact}&quot;
            </Text>
            <Pressable
              onPress={() => handleUndoMemory(item.id, item.memorySaved!.id)}>
              <Text style={[styles.memoryUndoText, {color: colors.textPrimary}]}>
                Undo
              </Text>
            </Pressable>
          </View>
        ) : null}

        {item.error && item.retryPrompt ? (
          <Pressable
            onPress={() => executeChatTurn(item.retryPrompt!, {speakReply: false})}
            style={[
              styles.retryBtn,
              {backgroundColor: colors.accent, borderColor: colors.accent},
            ]}>
            <Text style={[styles.retryText, {color: colors.accentText}]}>
              Retry
            </Text>
          </Pressable>
        ) : null}

        {item.actionFeedback ? (
          <View
            style={[
              styles.feedbackRow,
              {
                backgroundColor: colors.card,
                borderColor: item.actionFeedback.ok
                  ? colors.borderStrong
                  : colors.errorBorder,
              },
            ]}>
            {item.actionFeedback.ok ? (
              <CheckCircleIcon size={14} color={colors.textPrimary} />
            ) : (
              <AlertCircleIcon size={14} color={colors.error} />
            )}
            <Text style={[styles.feedbackText, {color: colors.textSecondary}]}>
              {item.actionFeedback.message}
            </Text>
          </View>
        ) : null}

        {item.confirmCard ? (
          <View
            style={[
              styles.confirmBox,
              {backgroundColor: colors.card, borderColor: colors.borderStrong},
            ]}>
            <Text style={[styles.confirmTitle, {color: colors.textPrimary}]}>
              {item.confirmCard.summary}
            </Text>
            {item.confirmCard.resolvedState === 'pending' ? (
              item.confirmCard.contactCandidates ? (
                <View style={styles.candidateList}>
                  {item.confirmCard.contactCandidates.map((c, idx) => (
                    <Pressable
                      key={`${c.number}-${idx}`}
                      onPress={() =>
                        handleConfirmAction(item.id, {
                          type: 'dial_phone',
                          contact_name: c.name,
                          phone_number: c.number,
                        })
                      }
                      style={[
                        styles.candidateBtn,
                        {backgroundColor: colors.cardElevated, borderColor: colors.border},
                      ]}>
                      <Text style={[styles.candidateName, {color: colors.textPrimary}]}>
                        {c.name} · {c.number}
                      </Text>
                    </Pressable>
                  ))}
                  <Pressable
                    onPress={() => handleCancelConfirm(item.id)}
                    style={[styles.cancelBtn, {borderColor: colors.border}]}>
                    <Text style={[styles.cancelText, {color: colors.textSecondary}]}>
                      Cancel
                    </Text>
                  </Pressable>
                </View>
              ) : (
                <View style={styles.confirmActions}>
                  <Pressable
                    onPress={() => handleConfirmAction(item.id, item.confirmCard!.action)}
                    style={[styles.confirmBtn, {backgroundColor: colors.accent}]}>
                    <Text style={[styles.confirmBtnText, {color: colors.accentText}]}>
                      {item.confirmCard.action.type === 'set_reminder'
                        ? 'Create Reminder'
                        : 'Open Dialer'}
                    </Text>
                  </Pressable>
                  <Pressable
                    onPress={() => handleCancelConfirm(item.id)}
                    style={[styles.cancelBtn, {borderColor: colors.border}]}>
                    <Text style={[styles.cancelText, {color: colors.textSecondary}]}>
                      Cancel
                    </Text>
                  </Pressable>
                </View>
              )
            ) : (
              <Text style={[styles.resolvedNote, {color: colors.textMuted}]}>
                {item.confirmCard.resolvedState === 'confirmed'
                  ? item.confirmCard.action.type === 'set_reminder'
                    ? 'Reminder opened.'
                    : 'Dialer opened.'
                  : 'Cancelled.'}
              </Text>
            )}
          </View>
        ) : null}

        {!item.pending && item.text ? (
          <View style={styles.msgToolbar}>
            <Pressable
              onPress={() => handleCopyMessage(item.id, item.text)}
              style={styles.toolBtn}>
              <CopyIcon
                size={13}
                color={colors.textSecondary}
                bgColor={colors.bg}
              />
              <Text style={[styles.toolBtnText, {color: colors.textSecondary}]}>
                {copiedId === item.id ? 'Copied' : 'Copy'}
              </Text>
            </Pressable>

            <Pressable
              onPress={async () => {
                if (isSpeakingThis) {
                  await stopSpeaking();
                  setSpeakingMsgId(null);
                } else {
                  await speakMessage(item.text, item.id);
                }
              }}
              style={styles.toolBtn}>
              {isSpeakingThis ? (
                <StopSquareIcon size={13} color={colors.textPrimary} />
              ) : (
                <VolumeIcon size={13} color={colors.textSecondary} />
              )}
              <Text style={[styles.toolBtnText, {color: colors.textSecondary}]}>
                {isSpeakingThis ? 'Stop' : 'Read aloud'}
              </Text>
            </Pressable>

            {!item.error ? (
              <Pressable
                onPress={() => handleRegenerateMessage(item.id)}
                style={styles.toolBtn}>
                <RefreshIcon size={13} color={colors.textSecondary} />
                <Text style={[styles.toolBtnText, {color: colors.textSecondary}]}>
                  Regenerate
                </Text>
              </Pressable>
            ) : null}

            <Pressable
              onPress={() => handleShareMessage(item.text)}
              style={styles.toolBtn}>
              <ShareIcon size={13} color={colors.textSecondary} />
              <Text style={[styles.toolBtnText, {color: colors.textSecondary}]}>
                Share
              </Text>
            </Pressable>
          </View>
        ) : null}
      </View>
    );
  };

  return (
    <View
      ref={rootRef}
      onLayout={e => {
        rootBottomRef.current = e.nativeEvent.layout.y + e.nativeEvent.layout.height;
      }}
      style={[
        styles.root,
        {
          backgroundColor: colors.bg,
          paddingTop: insets.top,
        },
      ]}>
      <StatusBar
        barStyle={colors.mode === 'dark' ? 'light-content' : 'dark-content'}
      />

      {/* ChatGPT / Claude header */}
      <View style={[styles.header, {borderBottomColor: colors.border}]}>
        <Pressable
          onPress={() => {
            setHistoryOpen(true);
            refreshSessions(sessionSearch);
          }}
          style={[
            styles.iconCircleBtn,
            {backgroundColor: colors.card, borderColor: colors.border},
          ]}
          accessibilityLabel="Open chat history">
          <MenuHamburgerIcon size={18} color={colors.textPrimary} />
        </Pressable>

        <Pressable
          onPress={() => setModeMenuOpen(true)}
          style={styles.titleBlock}>
          <View style={styles.titleRow}>
            <Text style={[styles.title, {color: colors.textPrimary}]}>Alfred</Text>
            <View
              style={[
                styles.modeBadge,
                {backgroundColor: colors.card, borderColor: colors.border},
              ]}>
              <Text style={[styles.modeBadgeText, {color: colors.textSecondary}]}>
                {MODE_OPTIONS.find(m => m.id === chatMode)?.label ?? 'Auto'}
              </Text>
              <ChevronDownIcon size={11} color={colors.textSecondary} />
            </View>
          </View>
          <Text style={[styles.subtitle, {color: colors.textSecondary}]}>
            {headerSubtitle}
          </Text>
        </Pressable>

        <View style={styles.headerRight}>
          <Pressable
            onPress={() => setShowSettings(true)}
            style={[
              styles.iconCircleBtn,
              {backgroundColor: colors.card, borderColor: colors.border},
            ]}
            accessibilityLabel="Open settings">
            <SettingsGearIcon size={17} color={colors.textPrimary} />
          </Pressable>

          <Pressable
            onPress={handleNewChat}
            style={[
              styles.iconCircleBtn,
              {backgroundColor: colors.card, borderColor: colors.border},
            ]}
            accessibilityLabel="New chat">
            <NewChatBubbleIcon size={18} color={colors.textPrimary} />
          </Pressable>
        </View>
      </View>

      {toastText ? (
        <View
          style={[
            styles.toastPill,
            {backgroundColor: colors.cardElevated, borderColor: colors.borderStrong},
          ]}>
          <Text style={[styles.toastLabel, {color: colors.textPrimary}]}>
            {toastText}
          </Text>
        </View>
      ) : null}

      {/* Wake phrase live banner */}
      {voiceMode === 'wake' ? (
        <View
          style={[
            styles.wakeBanner,
            {backgroundColor: colors.cardElevated, borderColor: colors.borderStrong},
          ]}>
          <Text style={[styles.wakeBannerText, {color: colors.textPrimary}]}>
            Listening for &quot;Hey Alfred&quot; · Say &quot;Alfred quit now&quot; to
            exit
          </Text>
          <Pressable
            onPress={async () => {
              wakeEnabledRef.current = false;
              setWakePhraseEnabled(false);
              await saveWakePhraseEnabled(false);
              updateVoiceMode('idle');
              await stopListening();
            }}>
            <Text style={[styles.wakePauseText, {color: colors.textSecondary}]}>
              Pause
            </Text>
          </Pressable>
        </View>
      ) : null}

      {/* Main area */}
      <View
        style={[
          styles.flexBody,
          {paddingBottom: keyboardOffset > 0 ? keyboardOffset : insets.bottom},
        ]}>
        {messages.length === 0 ? (
          <View style={styles.welcomeWrap}>
            <View style={styles.greetingHero}>
              <AlfredLogo size={54} borderColor={colors.borderStrong} />
              <Text style={[styles.greetingText, {color: colors.textPrimary}]}>
                {timeGreeting()}, how{'\n'}can I help you today?
              </Text>
            </View>

            <View style={styles.cardsGrid}>
              {STARTER_CARDS.map(card => (
                <Pressable
                  key={card.id}
                  onPress={() => executeChatTurn(card.prompt, {speakReply: false})}
                  style={[
                    styles.starterCard,
                    {backgroundColor: colors.card, borderColor: colors.border},
                  ]}>
                  {renderStarterIcon(card.kind)}
                  <Text style={[styles.starterTitle, {color: colors.textPrimary}]}>
                    {card.title}
                  </Text>
                </Pressable>
              ))}
            </View>
          </View>
        ) : (
          <FlatList
            ref={listRef}
            data={messages}
            keyExtractor={m => m.id}
            renderItem={renderMessage}
            contentContainerStyle={styles.listContent}
            keyboardShouldPersistTaps="handled"
            onScroll={handleListScroll}
            scrollEventThrottle={100}
            onContentSizeChange={() => scrollToLatest(false)}
          />
        )}

        {showScrollBottom && messages.length > 0 ? (
          <Pressable
            onPress={() => {
              isNearBottomRef.current = true;
              setShowScrollBottom(false);
              scrollToLatest(true, true);
            }}
            style={[
              styles.jumpBottomBtn,
              {backgroundColor: colors.cardElevated, borderColor: colors.borderStrong},
            ]}
            accessibilityLabel="Jump to bottom">
            <ChevronDownIcon size={16} color={colors.textPrimary} />
          </Pressable>
        ) : null}

        {voiceMode === 'ptt' ? (
          <View
            style={[
              styles.listeningChip,
              {backgroundColor: colors.cardElevated, borderColor: colors.borderStrong},
            ]}>
            <Text style={[styles.listeningText, {color: colors.textPrimary}]}>
              {partialText ? `"${partialText}"` : 'Listening... speak now'}
            </Text>
          </View>
        ) : null}

        {attachments.length > 0 || webSearchMode === 'on' ? (
          <ScrollView
            horizontal
            showsHorizontalScrollIndicator={false}
            contentContainerStyle={styles.composerAttachBar}>
            {webSearchMode === 'on' ? (
              <Pressable
                onPress={handleCycleWebSearch}
                style={[
                  styles.attachChip,
                  {backgroundColor: colors.cardElevated, borderColor: colors.borderStrong},
                ]}>
                <GlobeIcon size={13} color={colors.textPrimary} />
                <Text style={[styles.attachChipText, {color: colors.textPrimary}]}>
                  Web Search On ×
                </Text>
              </Pressable>
            ) : null}
            {attachments.map((att, idx) => (
              <View
                key={`${att.name}-${idx}`}
                style={[
                  styles.attachChip,
                  {backgroundColor: colors.card, borderColor: colors.border},
                ]}>
                {att.kind === 'image' && att.dataBase64 ? (
                  <Image
                    source={{uri: `data:image/jpeg;base64,${att.dataBase64}`}}
                    style={styles.attachChipThumb}
                  />
                ) : (
                  <DocumentCardIcon size={13} color={colors.textSecondary} />
                )}
                <Text
                  numberOfLines={1}
                  style={[styles.attachChipText, {color: colors.textPrimary}]}>
                  {att.name}
                </Text>
                <Pressable
                  onPress={() =>
                    setAttachments(prev => prev.filter((_, i) => i !== idx))
                  }
                  hitSlop={6}>
                  <CloseXIcon size={12} color={colors.textSecondary} />
                </Pressable>
              </View>
            ))}
          </ScrollView>
        ) : null}

        {/* ChatGPT monochrome composer capsule */}
        <View style={styles.composerOuter}>
          <View
            style={[
              styles.composerCapsule,
              {
                backgroundColor: colors.composerBg,
                borderColor:
                  voiceMode === 'ptt' ? colors.borderStrong : colors.border,
              },
            ]}>
            <Pressable
              onPress={() => setToolsSheetOpen(true)}
              style={[
                styles.plusBtn,
                {backgroundColor: colors.card, borderColor: colors.border},
              ]}
              accessibilityLabel="Attachments and tools">
              <PlusIcon size={16} color={colors.textPrimary} />
            </Pressable>

            <TextInput
              value={input}
              onChangeText={setInput}
              placeholder="Message Alfred..."
              placeholderTextColor={colors.textMuted}
              multiline
              maxLength={4000}
              style={[styles.textInput, {color: colors.textPrimary}]}
              editable={!sending}
            />

            <Pressable
              onPress={togglePttMic}
              style={[
                styles.micBtn,
                voiceMode === 'ptt' && {
                  backgroundColor: colors.accent,
                },
              ]}
              accessibilityLabel="Voice dictation">
              <MicIcon
                size={19}
                color={
                  voiceMode === 'ptt' ? colors.accentText : colors.textSecondary
                }
              />
            </Pressable>

            {sending ? (
              <Pressable
                onPress={handleStopGenerating}
                style={[styles.circlePrimaryBtn, {backgroundColor: colors.accent}]}
                accessibilityLabel="Stop generating">
                <StopSquareIcon size={15} color={colors.accentText} />
              </Pressable>
            ) : speakingMsgId ? (
              <Pressable
                onPress={async () => {
                  await stopSpeaking();
                  setSpeakingMsgId(null);
                }}
                style={[styles.circlePrimaryBtn, {backgroundColor: colors.accent}]}
                accessibilityLabel="Stop reading aloud">
                <StopSquareIcon size={16} color={colors.accentText} />
              </Pressable>
            ) : hasTypedInput ? (
              <Pressable
                onPress={() => executeChatTurn(input, {speakReply: false})}
                style={[styles.circlePrimaryBtn, {backgroundColor: colors.accent}]}
                accessibilityLabel="Send message">
                <SendArrowIcon size={18} color={colors.accentText} />
              </Pressable>
            ) : (
              <Pressable
                onPress={openVoiceCall}
                style={[styles.circlePrimaryBtn, {backgroundColor: colors.accent}]}
                accessibilityLabel="Start voice call">
                <WaveformIcon size={18} color={colors.accentText} />
              </Pressable>
            )}
          </View>
        </View>
      </View>

      <HistoryDrawer
        visible={historyOpen}
        colors={colors}
        sessions={sessions}
        loading={loadingSessions}
        activeSessionId={sessionId}
        temporaryMode={temporaryMode}
        searchQuery={sessionSearch}
        onSearchChange={q => {
          setSessionSearch(q);
          refreshSessions(q);
        }}
        onSelectSession={handleSelectSession}
        onNewChat={handleNewChat}
        onToggleTemporary={handleToggleTemporary}
        onPinSession={handlePinSession}
        onRenameSession={handleRenameSession}
        onDeleteSession={handleDeleteSession}
        onOpenSettings={() => setShowSettings(true)}
        onClose={() => setHistoryOpen(false)}
      />

      <SettingsModal
        visible={showSettings}
        onClose={() => setShowSettings(false)}
        themeMode={themeMode}
        language={language}
        voiceSource={voiceSource}
        voiceMap={voiceMap}
        voiceTone={voiceTone}
        speechRate={speechRate}
        wakePhraseEnabled={wakePhraseEnabled}
        baseUrl={baseUrl}
        token={token}
        conn={conn}
        onSave={handleSaveSettings}
        onClearHistory={handleClearCurrentChat}
      />

      <ArtifactModal
        artifact={activeArtifact}
        colors={colors}
        onClose={() => setActiveArtifact(null)}
      />

      {/* Mode & Web Search menu */}
      <Modal
        visible={modeMenuOpen}
        transparent
        animationType="fade"
        onRequestClose={() => setModeMenuOpen(false)}>
        <Pressable
          style={styles.sheetBackdrop}
          onPress={() => setModeMenuOpen(false)}>
          <Pressable
            style={[
              styles.sheetCard,
              {backgroundColor: colors.surface, borderColor: colors.border},
            ]}>
            <Text style={[styles.sheetTitle, {color: colors.textPrimary}]}>
              Response Mode
            </Text>
            {MODE_OPTIONS.map(opt => {
              const active = chatMode === opt.id;
              return (
                <Pressable
                  key={opt.id}
                  onPress={() => handleSelectMode(opt.id)}
                  style={[
                    styles.sheetRowBtn,
                    {
                      backgroundColor: active ? colors.cardElevated : colors.card,
                      borderColor: active ? colors.borderStrong : colors.border,
                    },
                  ]}>
                  <View style={styles.flexBody}>
                    <Text style={[styles.sheetRowTitle, {color: colors.textPrimary}]}>
                      {opt.label}
                    </Text>
                    <Text style={[styles.sheetRowDesc, {color: colors.textSecondary}]}>
                      {opt.desc}
                    </Text>
                  </View>
                  {active ? (
                    <CheckCircleIcon size={16} color={colors.textPrimary} />
                  ) : null}
                </Pressable>
              );
            })}

            <Pressable
              onPress={() => {
                handleCycleWebSearch();
              }}
              style={[
                styles.sheetRowBtn,
                {backgroundColor: colors.card, borderColor: colors.border, marginTop: 4},
              ]}>
              <GlobeIcon size={17} color={colors.textPrimary} />
              <View style={styles.flexBody}>
                <Text style={[styles.sheetRowTitle, {color: colors.textPrimary}]}>
                  Web Search: {webSearchMode.toUpperCase()}
                </Text>
                <Text style={[styles.sheetRowDesc, {color: colors.textSecondary}]}>
                  Tap to switch Auto, Always On, or Off
                </Text>
              </View>
            </Pressable>
          </Pressable>
        </Pressable>
      </Modal>

      {/* Composer + Attachments & Quick Tools Sheet */}
      <Modal
        visible={toolsSheetOpen}
        transparent
        animationType="slide"
        onRequestClose={() => setToolsSheetOpen(false)}>
        <Pressable
          style={styles.sheetBackdrop}
          onPress={() => setToolsSheetOpen(false)}>
          <Pressable
            style={[
              styles.sheetCard,
              {
                backgroundColor: colors.surface,
                borderColor: colors.border,
                paddingBottom: Math.max(insets.bottom + 14, 20),
              },
            ]}>
            <Text style={[styles.sheetTitle, {color: colors.textPrimary}]}>
              Attach &amp; Tools
            </Text>

            <View style={styles.attachGrid}>
              <Pressable
                onPress={handlePickCamera}
                style={[
                  styles.attachTile,
                  {backgroundColor: colors.card, borderColor: colors.border},
                ]}>
                <Text style={[styles.attachTileTitle, {color: colors.textPrimary}]}>
                  Camera
                </Text>
                <Text style={[styles.attachTileSub, {color: colors.textSecondary}]}>
                  Take photo
                </Text>
              </Pressable>

              <Pressable
                onPress={handlePickGallery}
                style={[
                  styles.attachTile,
                  {backgroundColor: colors.card, borderColor: colors.border},
                ]}>
                <Text style={[styles.attachTileTitle, {color: colors.textPrimary}]}>
                  Photos
                </Text>
                <Text style={[styles.attachTileSub, {color: colors.textSecondary}]}>
                  Pick image
                </Text>
              </Pressable>

              <Pressable
                onPress={handlePickDoc}
                style={[
                  styles.attachTile,
                  {backgroundColor: colors.card, borderColor: colors.border},
                ]}>
                <Text style={[styles.attachTileTitle, {color: colors.textPrimary}]}>
                  File / PDF
                </Text>
                <Text style={[styles.attachTileSub, {color: colors.textSecondary}]}>
                  Docs &amp; code
                </Text>
              </Pressable>
            </View>

            <Pressable
              onPress={() => {
                handleCycleWebSearch();
                setToolsSheetOpen(false);
              }}
              style={[
                styles.sheetRowBtn,
                {backgroundColor: colors.card, borderColor: colors.border},
              ]}>
              <GlobeIcon size={17} color={colors.textPrimary} />
              <Text style={[styles.sheetRowTitle, {color: colors.textPrimary, flex: 1}]}>
                Web Search ({webSearchMode === 'on' ? 'Always On' : webSearchMode === 'off' ? 'Off' : 'Auto'})
              </Text>
            </Pressable>

            <Text style={[styles.sheetSectionLabel, {color: colors.textMuted}]}>
              Quick Prompts
            </Text>
            <View style={styles.quickPromptsWrap}>
              {QUICK_PROMPTS.map(qp => (
                <Pressable
                  key={qp.label}
                  onPress={() => {
                    setToolsSheetOpen(false);
                    setInput(prev =>
                      prev.trim() ? `${qp.prefix}${prev.trim()}` : qp.prefix,
                    );
                  }}
                  style={[
                    styles.quickPromptPill,
                    {backgroundColor: colors.card, borderColor: colors.border},
                  ]}>
                  <Text style={[styles.quickPromptText, {color: colors.textPrimary}]}>
                    {qp.label}
                  </Text>
                </Pressable>
              ))}
            </View>
          </Pressable>
        </Pressable>
      </Modal>

      {/* Edit / Copy User Message Modal */}
      <Modal
        visible={Boolean(editingMsg)}
        transparent
        animationType="fade"
        onRequestClose={() => setEditingMsg(null)}>
        <Pressable
          style={styles.sheetBackdrop}
          onPress={() => setEditingMsg(null)}>
          <Pressable
            style={[
              styles.sheetCard,
              {backgroundColor: colors.surface, borderColor: colors.border},
            ]}>
            <Text style={[styles.sheetTitle, {color: colors.textPrimary}]}>
              Edit or Copy Message
            </Text>
            <TextInput
              value={editingMsg?.text ?? ''}
              onChangeText={t =>
                setEditingMsg(prev => (prev ? {...prev, text: t} : null))
              }
              multiline
              style={[
                styles.editBox,
                {
                  backgroundColor: colors.card,
                  color: colors.textPrimary,
                  borderColor: colors.borderStrong,
                },
              ]}
            />
            <View style={styles.editActions}>
              <Pressable
                onPress={async () => {
                  if (editingMsg?.text) {
                    await copyTextToClipboard(editingMsg.text);
                    showToast('Copied');
                  }
                  setEditingMsg(null);
                }}
                style={[
                  styles.confirmBtn,
                  {backgroundColor: colors.card, borderColor: colors.border, borderWidth: 1},
                ]}>
                <Text style={[styles.confirmBtnText, {color: colors.textPrimary}]}>
                  Copy
                </Text>
              </Pressable>

              <Pressable
                onPress={handleSubmitUserEdit}
                style={[styles.confirmBtn, {backgroundColor: colors.accent}]}>
                <Text style={[styles.confirmBtnText, {color: colors.accentText}]}>
                  Save &amp; Resend
                </Text>
              </Pressable>
            </View>
          </Pressable>
        </Pressable>
      </Modal>

      <VoiceCallOverlay
        visible={callOpen}
        colors={colors}
        phase={callPhase}
        muted={callMuted}
        partialTranscript={partialText}
        lastUserLine={callLastUser}
        lastReplyLine={callLastReply}
        statusNote={callStatusNote}
        onToggleMute={handleToggleCallMute}
        onInterruptOrSpeak={handleCallOrbTap}
        onEndCall={closeVoiceCall}
      />

      {showSplash ? <SplashOverlay onFinish={() => setShowSplash(false)} /> : null}
    </View>
  );
}

export default function App() {
  return (
    <SafeAreaProvider>
      <AlfredChatScreen />
    </SafeAreaProvider>
  );
}

const styles = StyleSheet.create({
  root: {
    flex: 1,
  },
  flexBody: {
    flex: 1,
  },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 16,
    paddingVertical: 10,
    borderBottomWidth: 1,
  },
  iconCircleBtn: {
    width: 38,
    height: 38,
    borderRadius: 19,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  titleBlock: {
    alignItems: 'center',
  },
  title: {
    fontSize: 20,
    fontFamily: 'serif',
    fontWeight: '600',
  },
  subtitle: {
    fontSize: 11,
    marginTop: 1,
    letterSpacing: 0.3,
  },
  toastPill: {
    alignSelf: 'center',
    marginTop: 8,
    paddingHorizontal: 14,
    paddingVertical: 5,
    borderRadius: 999,
    borderWidth: 1,
  },
  toastLabel: {
    fontSize: 12,
    fontWeight: '600',
  },
  wakeBanner: {
    marginHorizontal: 14,
    marginTop: 8,
    borderRadius: 12,
    borderWidth: 1,
    paddingVertical: 8,
    paddingHorizontal: 12,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 10,
  },
  wakeBannerText: {
    flex: 1,
    fontSize: 12,
    fontWeight: '500',
  },
  wakePauseText: {
    fontSize: 12.5,
    fontWeight: '700',
  },
  welcomeWrap: {
    flex: 1,
    paddingHorizontal: 18,
    justifyContent: 'center',
    gap: 28,
  },
  greetingHero: {
    alignItems: 'center',
    gap: 16,
  },
  greetingText: {
    fontSize: 24,
    lineHeight: 31,
    fontWeight: '500',
    textAlign: 'center',
  },
  cardsGrid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 10,
    justifyContent: 'space-between',
  },
  starterCard: {
    width: '48.3%',
    borderRadius: 16,
    borderWidth: 1,
    padding: 14,
    gap: 10,
    minHeight: 82,
    justifyContent: 'space-between',
  },
  starterTitle: {
    fontSize: 14,
    fontWeight: '500',
  },
  listContent: {
    paddingHorizontal: 16,
    paddingTop: 16,
    paddingBottom: 20,
    gap: 18,
  },
  userRow: {
    flexDirection: 'row',
    justifyContent: 'flex-end',
  },
  userBubble: {
    maxWidth: '82%',
    borderRadius: 20,
    borderWidth: 1,
    paddingHorizontal: 16,
    paddingVertical: 11,
  },
  userText: {
    fontSize: 15.5,
    lineHeight: 22,
  },
  assistantTurn: {
    gap: 8,
  },
  assistantHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  assistantLabel: {
    fontSize: 13.5,
    fontWeight: '600',
  },
  thinkingWrap: {
    paddingLeft: 2,
    paddingVertical: 4,
  },
  retryBtn: {
    alignSelf: 'flex-start',
    marginTop: 6,
    paddingHorizontal: 14,
    paddingVertical: 7,
    borderRadius: 999,
    borderWidth: 1,
  },
  retryText: {
    fontSize: 13,
    fontWeight: '600',
  },
  feedbackRow: {
    marginTop: 4,
    borderRadius: 12,
    borderWidth: 1,
    paddingHorizontal: 12,
    paddingVertical: 9,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  feedbackText: {
    flex: 1,
    fontSize: 13,
    lineHeight: 18,
  },
  confirmBox: {
    marginTop: 6,
    borderRadius: 14,
    borderWidth: 1,
    padding: 12,
    gap: 10,
  },
  confirmTitle: {
    fontSize: 14,
    fontWeight: '600',
  },
  confirmActions: {
    flexDirection: 'row',
    gap: 8,
  },
  confirmBtn: {
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: 999,
  },
  confirmBtnText: {
    fontSize: 13,
    fontWeight: '600',
  },
  cancelBtn: {
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: 999,
    borderWidth: 1,
  },
  cancelText: {
    fontSize: 13,
    fontWeight: '500',
  },
  candidateList: {
    gap: 6,
  },
  candidateBtn: {
    borderRadius: 10,
    borderWidth: 1,
    paddingHorizontal: 12,
    paddingVertical: 9,
  },
  candidateName: {
    fontSize: 13.5,
    fontWeight: '500',
  },
  resolvedNote: {
    fontSize: 12.5,
  },
  msgToolbar: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 16,
    marginTop: 2,
  },
  toolBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    paddingVertical: 4,
  },
  toolBtnText: {
    fontSize: 12.5,
    fontWeight: '500',
  },
  listeningChip: {
    marginHorizontal: 16,
    marginBottom: 8,
    borderRadius: 14,
    borderWidth: 1,
    paddingHorizontal: 14,
    paddingVertical: 9,
  },
  listeningText: {
    fontSize: 13.5,
    fontStyle: 'italic',
  },
  composerOuter: {
    paddingHorizontal: 14,
    paddingTop: 6,
    paddingBottom: 10,
  },
  composerCapsule: {
    flexDirection: 'row',
    alignItems: 'flex-end',
    borderRadius: 26,
    borderWidth: 1,
    paddingLeft: 8,
    paddingRight: 7,
    paddingVertical: 6,
    gap: 6,
  },
  plusBtn: {
    width: 34,
    height: 34,
    borderRadius: 17,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 2,
  },
  textInput: {
    flex: 1,
    fontSize: 15.5,
    lineHeight: 21,
    maxHeight: 112,
    paddingTop: 7,
    paddingBottom: 7,
  },
  micBtn: {
    width: 36,
    height: 36,
    borderRadius: 18,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 1,
  },
  circlePrimaryBtn: {
    width: 36,
    height: 36,
    borderRadius: 18,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 1,
  },
  titleRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
  },
  headerRight: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  modeBadge: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 3,
    paddingHorizontal: 7,
    paddingVertical: 2,
    borderRadius: 999,
    borderWidth: 1,
  },
  modeBadgeText: {
    fontSize: 11,
    fontWeight: '600',
  },
  userAttStrip: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    justifyContent: 'flex-end',
    gap: 6,
    marginBottom: 6,
  },
  userAttThumb: {
    width: 110,
    height: 110,
    borderRadius: 12,
    borderWidth: 1,
  },
  docBadge: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    paddingHorizontal: 10,
    paddingVertical: 6,
    borderRadius: 10,
    borderWidth: 1,
    maxWidth: 220,
  },
  docBadgeText: {
    fontSize: 12,
    fontWeight: '500',
  },
  thoughtPill: {
    marginLeft: 6,
    paddingHorizontal: 8,
    paddingVertical: 3,
    borderRadius: 999,
    borderWidth: 1,
  },
  thoughtPillText: {
    fontSize: 11,
    fontWeight: '600',
  },
  thoughtBox: {
    borderWidth: 1,
    borderRadius: 10,
    paddingHorizontal: 10,
    paddingVertical: 8,
    marginBottom: 4,
  },
  thoughtText: {
    fontSize: 12.5,
    lineHeight: 18,
  },
  sourcesRow: {
    gap: 6,
    paddingVertical: 4,
  },
  sourceChip: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: 999,
    borderWidth: 1,
    maxWidth: 185,
  },
  sourceChipText: {
    fontSize: 11.5,
    fontWeight: '600',
  },
  memoryChip: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
    paddingHorizontal: 10,
    paddingVertical: 6,
    borderRadius: 10,
    borderWidth: 1,
  },
  memoryChipText: {
    flex: 1,
    fontSize: 11.5,
  },
  memoryUndoText: {
    fontSize: 11.5,
    fontWeight: '700',
  },
  jumpBottomBtn: {
    position: 'absolute',
    right: 18,
    bottom: 78,
    width: 36,
    height: 36,
    borderRadius: 18,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  composerAttachBar: {
    paddingHorizontal: 14,
    paddingBottom: 6,
    gap: 8,
  },
  attachChip: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: 10,
    paddingVertical: 6,
    borderRadius: 999,
    borderWidth: 1,
    maxWidth: 200,
  },
  attachChipThumb: {
    width: 20,
    height: 20,
    borderRadius: 5,
  },
  attachChipText: {
    fontSize: 12,
    fontWeight: '500',
    flexShrink: 1,
  },
  sheetBackdrop: {
    flex: 1,
    backgroundColor: 'rgba(0,0,0,0.55)',
    justifyContent: 'flex-end',
    padding: 14,
  },
  sheetCard: {
    borderRadius: 20,
    borderWidth: 1,
    padding: 16,
    gap: 10,
  },
  sheetTitle: {
    fontSize: 16,
    fontWeight: '700',
    marginBottom: 2,
  },
  sheetRowBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    padding: 12,
    borderRadius: 12,
    borderWidth: 1,
  },
  sheetRowTitle: {
    fontSize: 14,
    fontWeight: '600',
  },
  sheetRowDesc: {
    fontSize: 12,
    marginTop: 1,
  },
  attachGrid: {
    flexDirection: 'row',
    gap: 8,
  },
  attachTile: {
    flex: 1,
    borderWidth: 1,
    borderRadius: 12,
    paddingVertical: 12,
    paddingHorizontal: 10,
    alignItems: 'center',
  },
  attachTileTitle: {
    fontSize: 13.5,
    fontWeight: '700',
  },
  attachTileSub: {
    fontSize: 11,
    marginTop: 2,
  },
  sheetSectionLabel: {
    fontSize: 11.5,
    fontWeight: '700',
    textTransform: 'uppercase',
    marginTop: 4,
  },
  quickPromptsWrap: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
  },
  quickPromptPill: {
    paddingHorizontal: 11,
    paddingVertical: 7,
    borderRadius: 999,
    borderWidth: 1,
  },
  quickPromptText: {
    fontSize: 12.5,
    fontWeight: '600',
  },
  editBox: {
    borderWidth: 1,
    borderRadius: 12,
    padding: 12,
    minHeight: 88,
    maxHeight: 180,
    fontSize: 14.5,
    textAlignVertical: 'top',
  },
  editActions: {
    flexDirection: 'row',
    justifyContent: 'flex-end',
    gap: 8,
  },
});
