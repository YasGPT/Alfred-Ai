import {PermissionsAndroid, Platform} from 'react-native';
import Voice, {
  SpeechErrorEvent,
  SpeechResultsEvent,
} from '@react-native-voice/voice';
import Tts from 'react-native-tts';

export type AppLanguage = 'en' | 'ta' | 'hi';

export const LANGUAGES: {code: AppLanguage; label: string; locale: string}[] = [
  {code: 'en', label: 'English', locale: 'en-IN'},
  {code: 'ta', label: 'Tamil', locale: 'ta-IN'},
  {code: 'hi', label: 'Hindi', locale: 'hi-IN'},
];

export function localeFor(lang: AppLanguage): string {
  return LANGUAGES.find(l => l.code === lang)?.locale ?? 'en-IN';
}

export async function ensureMicPermission(): Promise<boolean> {
  if (Platform.OS !== 'android') return true;
  const granted = await PermissionsAndroid.request(
    PermissionsAndroid.PERMISSIONS.RECORD_AUDIO,
    {
      title: 'Microphone permission',
      message: 'Alfred needs the microphone for push-to-talk voice input.',
      buttonPositive: 'Allow',
      buttonNegative: 'Deny',
    },
  );
  return granted === PermissionsAndroid.RESULTS.GRANTED;
}

export function initVoiceHandlers(handlers: {
  onResults?: (text: string) => void;
  onPartial?: (text: string) => void;
  onEnd?: () => void;
  onError?: (message: string) => void;
}): void {
  Voice.onSpeechResults = (e: SpeechResultsEvent) => {
    const text = e.value?.[0];
    if (text) handlers.onResults?.(text);
  };
  Voice.onSpeechPartialResults = (e: SpeechResultsEvent) => {
    const text = e.value?.[0];
    if (text) handlers.onPartial?.(text);
  };
  Voice.onSpeechEnd = () => handlers.onEnd?.();
  Voice.onSpeechError = (e: SpeechErrorEvent) => {
    handlers.onError?.(e.error?.message ?? 'Speech recognition failed');
  };
}

export async function startListening(lang: AppLanguage): Promise<void> {
  await Voice.start(localeFor(lang));
}

export async function stopListening(): Promise<void> {
  try {
    await Voice.stop();
  } catch {
    // already stopped
  }
}

export async function destroyVoice(): Promise<void> {
  try {
    Voice.removeAllListeners();
    await Voice.destroy();
  } catch {
    // ignore
  }
}

export async function initTts(lang: AppLanguage): Promise<void> {
  const voices = await Tts.voices().catch(() => [] as string[]);
  const hasLang = voices.some(v =>
    String(v).toLowerCase().includes(localeFor(lang).toLowerCase()),
  );
  const target = hasLang ? localeFor(lang) : 'en-US';
  await Tts.setDefaultLanguage(target).catch(() => {});
  await Tts.setDefaultRate(0.5).catch(() => {});
}

export async function speak(text: string, lang: AppLanguage): Promise<void> {
  await initTts(lang);
  await Tts.speak(text.slice(0, 4000));
}

export async function stopSpeaking(): Promise<void> {
  try {
    await Tts.stop();
  } catch {
    // ignore
  }
}

export function onTtsFinish(handler: () => void): void {
  Tts.addEventListener('tts-finish', handler);
}
