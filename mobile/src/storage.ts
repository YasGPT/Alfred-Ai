import AsyncStorage from '@react-native-async-storage/async-storage';
import {DEFAULT_BACKEND_URL, STALE_DEFAULT_BACKEND_URLS} from './backendConfig';

const KEYS = {
  baseUrl: 'alfred.baseUrl',
  token: 'alfred.token',
  sessionId: 'alfred.sessionId',
  language: 'alfred.language',
  autoSpeak: 'alfred.autoSpeak',
  voiceMap: 'alfred.voiceMap',
  voiceTone: 'alfred.voiceTone',
  speechRate: 'alfred.speechRate',
  themeMode: 'alfred.themeMode',
  voiceSource: 'alfred.voiceSource',
  wakePhraseEnabled: 'alfred.wakePhraseEnabled',
  chatMode: 'alfred.chatMode',
  webSearchMode: 'alfred.webSearchMode',
  sessionsCache: 'alfred.sessionsCache',
  customInstructions: 'alfred.customInstructions',
  chatCachePrefix: 'alfred.chatCache.',
} as const;

export const DEFAULT_BASE_URL = DEFAULT_BACKEND_URL;

export type VoicePreferenceMap = Partial<Record<'en' | 'ta' | 'hi', string>>;
export type VoiceTone = 'deep' | 'warm' | 'standard';
export type SpeechRateOption = 0.85 | 1.0 | 1.15 | 1.3;
export type ThemeMode = 'dark' | 'light';
export type VoiceSource = 'aura' | 'device';

export interface CachedChatMessage {
  id: string;
  role: 'user' | 'assistant';
  text: string;
}

export async function loadBaseUrl(): Promise<string> {
  const raw = await AsyncStorage.getItem(KEYS.baseUrl);
  const cleaned = (raw ?? '').trim().replace(/\/+$/, '');
  if (!cleaned || STALE_DEFAULT_BACKEND_URLS.has(cleaned) || cleaned === DEFAULT_BASE_URL) {
    // Clear legacy or default values from AsyncStorage so updated builds do not get overridden.
    if (raw !== null) {
      await AsyncStorage.removeItem(KEYS.baseUrl);
    }
    return DEFAULT_BASE_URL;
  }
  return cleaned;
}

export async function saveBaseUrl(url: string): Promise<void> {
  const cleaned = url.trim().replace(/\/+$/, '');
  if (!cleaned || cleaned === DEFAULT_BASE_URL) {
    await AsyncStorage.removeItem(KEYS.baseUrl);
    return;
  }
  await AsyncStorage.setItem(KEYS.baseUrl, cleaned);
}

export async function loadToken(): Promise<string> {
  return (await AsyncStorage.getItem(KEYS.token)) ?? '';
}

export async function saveToken(token: string): Promise<void> {
  await AsyncStorage.setItem(KEYS.token, token.trim());
}

export async function loadSessionId(): Promise<string | null> {
  return AsyncStorage.getItem(KEYS.sessionId);
}

export async function saveSessionId(id: string): Promise<void> {
  await AsyncStorage.setItem(KEYS.sessionId, id);
}

export async function clearSessionId(): Promise<void> {
  await AsyncStorage.removeItem(KEYS.sessionId);
}

export async function loadLanguage(): Promise<string> {
  return (await AsyncStorage.getItem(KEYS.language)) ?? 'en';
}

export async function saveLanguage(lang: string): Promise<void> {
  await AsyncStorage.setItem(KEYS.language, lang);
}

export async function loadAutoSpeak(): Promise<boolean> {
  const raw = await AsyncStorage.getItem(KEYS.autoSpeak);
  return raw === null ? true : raw === '1';
}

export async function saveAutoSpeak(enabled: boolean): Promise<void> {
  await AsyncStorage.setItem(KEYS.autoSpeak, enabled ? '1' : '0');
}

export async function loadVoiceMap(): Promise<VoicePreferenceMap> {
  const raw = await AsyncStorage.getItem(KEYS.voiceMap);
  if (!raw) return {};
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

export async function saveVoiceMap(map: VoicePreferenceMap): Promise<void> {
  await AsyncStorage.setItem(KEYS.voiceMap, JSON.stringify(map));
}

export async function loadVoiceTone(): Promise<VoiceTone> {
  const raw = await AsyncStorage.getItem(KEYS.voiceTone);
  return raw === 'warm' || raw === 'standard' ? raw : 'deep';
}

export async function saveVoiceTone(tone: VoiceTone): Promise<void> {
  await AsyncStorage.setItem(KEYS.voiceTone, tone);
}

export async function loadSpeechRate(): Promise<SpeechRateOption> {
  const raw = await AsyncStorage.getItem(KEYS.speechRate);
  const num = raw ? Number(raw) : 1.0;
  if (num === 0.85 || num === 1.15 || num === 1.3) return num;
  return 1.0;
}

export async function saveSpeechRate(rate: SpeechRateOption): Promise<void> {
  await AsyncStorage.setItem(KEYS.speechRate, String(rate));
}

export async function loadThemeMode(): Promise<ThemeMode> {
  const raw = await AsyncStorage.getItem(KEYS.themeMode);
  return raw === 'light' ? 'light' : 'dark';
}

export async function saveThemeMode(mode: ThemeMode): Promise<void> {
  await AsyncStorage.setItem(KEYS.themeMode, mode);
}

export async function loadVoiceSource(): Promise<VoiceSource> {
  const raw = await AsyncStorage.getItem(KEYS.voiceSource);
  return raw === 'device' ? 'device' : 'aura';
}

export async function saveVoiceSource(source: VoiceSource): Promise<void> {
  await AsyncStorage.setItem(KEYS.voiceSource, source);
}

export async function loadWakePhraseEnabled(): Promise<boolean> {
  const raw = await AsyncStorage.getItem(KEYS.wakePhraseEnabled);
  return raw === '1';
}

export async function saveWakePhraseEnabled(enabled: boolean): Promise<void> {
  await AsyncStorage.setItem(KEYS.wakePhraseEnabled, enabled ? '1' : '0');
}

export async function loadCachedMessages(sessionId: string): Promise<CachedChatMessage[]> {
  if (!sessionId) return [];
  try {
    const raw = await AsyncStorage.getItem(`${KEYS.chatCachePrefix}${sessionId}`);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      m =>
        m &&
        typeof m.id === 'string' &&
        (m.role === 'user' || m.role === 'assistant') &&
        typeof m.text === 'string' &&
        m.text.trim().length > 0,
    );
  } catch {
    return [];
  }
}

export async function saveCachedMessages(
  sessionId: string,
  messages: CachedChatMessage[],
): Promise<void> {
  if (!sessionId) return;
  try {
    const trimmed = messages
      .filter(m => m.text && m.text.trim().length > 0)
      .slice(-60);
    await AsyncStorage.setItem(
      `${KEYS.chatCachePrefix}${sessionId}`,
      JSON.stringify(trimmed),
    );
  } catch {
    // Non-fatal storage limit error
  }
}

export async function clearCachedMessages(sessionId: string): Promise<void> {
  if (!sessionId) return;
  try {
    await AsyncStorage.removeItem(`${KEYS.chatCachePrefix}${sessionId}`);
  } catch {
    // ignore
  }
}

export type StoredChatMode = 'auto' | 'fast' | 'deep';
export type StoredWebSearchMode = 'auto' | 'on' | 'off';

export interface StoredSessionEntry {
  session_id: string;
  title: string;
  pinned?: boolean;
  mode?: StoredChatMode;
  updated_at: string;
  preview?: string;
}

export async function loadChatMode(): Promise<StoredChatMode> {
  const raw = await AsyncStorage.getItem(KEYS.chatMode);
  return raw === 'fast' || raw === 'deep' ? raw : 'auto';
}

export async function saveChatMode(mode: StoredChatMode): Promise<void> {
  await AsyncStorage.setItem(KEYS.chatMode, mode);
}

export async function loadWebSearchMode(): Promise<StoredWebSearchMode> {
  const raw = await AsyncStorage.getItem(KEYS.webSearchMode);
  return raw === 'on' || raw === 'off' ? raw : 'auto';
}

export async function saveWebSearchMode(mode: StoredWebSearchMode): Promise<void> {
  await AsyncStorage.setItem(KEYS.webSearchMode, mode);
}

export async function loadCachedSessions(): Promise<StoredSessionEntry[]> {
  try {
    const raw = await AsyncStorage.getItem(KEYS.sessionsCache);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export async function saveCachedSessions(sessions: StoredSessionEntry[]): Promise<void> {
  try {
    await AsyncStorage.setItem(KEYS.sessionsCache, JSON.stringify(sessions.slice(0, 50)));
  } catch {
    // ignore storage limits
  }
}

export async function loadCachedInstructions(): Promise<{
  about_user: string;
  response_style: string;
}> {
  try {
    const raw = await AsyncStorage.getItem(KEYS.customInstructions);
    if (!raw) return {about_user: '', response_style: ''};
    const parsed = JSON.parse(raw);
    return {
      about_user: String(parsed?.about_user ?? ''),
      response_style: String(parsed?.response_style ?? ''),
    };
  } catch {
    return {about_user: '', response_style: ''};
  }
}

export async function saveCachedInstructions(profile: {
  about_user: string;
  response_style: string;
}): Promise<void> {
  try {
    await AsyncStorage.setItem(KEYS.customInstructions, JSON.stringify(profile));
  } catch {
    // ignore
  }
}
