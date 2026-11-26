import AsyncStorage from '@react-native-async-storage/async-storage';

const KEYS = {
  baseUrl: 'alfred.baseUrl',
  token: 'alfred.token',
  sessionId: 'alfred.sessionId',
  language: 'alfred.language',
} as const;

export const DEFAULT_BASE_URL = 'http://192.168.0.114:8000';

export async function loadBaseUrl(): Promise<string> {
  return (await AsyncStorage.getItem(KEYS.baseUrl)) ?? DEFAULT_BASE_URL;
}

export async function saveBaseUrl(url: string): Promise<void> {
  await AsyncStorage.setItem(KEYS.baseUrl, url.trim().replace(/\/+$/, ''));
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
