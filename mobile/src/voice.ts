import {PermissionsAndroid, Platform} from 'react-native';
import Voice, {
  SpeechErrorEvent,
  SpeechResultsEvent,
} from '@react-native-voice/voice';
import Tts from 'react-native-tts';
import {playAudioBase64, stopAudioPlayback} from './actions';
import {synthesizeSpeech} from './api';
import {SpeechRateOption, VoiceSource, VoiceTone} from './storage';

export type AppLanguage = 'en' | 'ta' | 'hi';

export const VOICE_TONE_PRESETS: Record<
  VoiceTone,
  {label: string; pitch: number; rate: number}
> = {
  deep: {label: 'Deep Male', pitch: 0.80, rate: 0.46},
  warm: {label: 'Warm Male', pitch: 0.88, rate: 0.48},
  standard: {label: 'Natural', pitch: 1.0, rate: 0.50},
};

export const SPEECH_RATE_PRESETS: {value: SpeechRateOption; label: string}[] = [
  {value: 0.85, label: '0.85x'},
  {value: 1.0, label: '1.0x'},
  {value: 1.15, label: '1.15x'},
  {value: 1.3, label: '1.3x'},
];

export function friendlySpeechError(rawMessage: string): string {
  const low = (rawMessage || '').toLowerCase();
  if (/permission|insufficient|9\b/.test(low)) {
    return 'Microphone permission is blocked. Enable Mic in Android Settings or type your message below.';
  }
  if (/network|2\b|1\b|timeout/.test(low)) {
    return 'Speech recognition needs a stable connection — you can tap the mic again or type below.';
  }
  if (/no match|no speech|7\b|6\b/.test(low)) {
    return "I didn't catch that clearly. Tap the mic to speak again, or type your message below.";
  }
  if (/busy|8\b|audio|3\b/.test(low)) {
    return 'Microphone is busy right now. Wait a moment or type your message below.';
  }
  return rawMessage || 'Voice recognition paused — tap the mic or type below.';
}

export function isQuitCommand(text: string): boolean {
  const norm = text
    .toLowerCase()
    .replace(/[^a-z\s]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  if (!norm) return false;
  return (
    norm === 'alfred quit now' ||
    norm === 'quit now' ||
    norm === 'alfred quit' ||
    norm === 'quit alfred' ||
    norm === 'stop alfred' ||
    norm === 'alfred stop' ||
    norm === 'exit alfred' ||
    norm === 'alfred exit' ||
    /\balfred\s+(?:quit|exit|stop)\s+now\b/.test(norm) ||
    /^(?:hey|hello|ok|okay)\s+alfred\s+(?:quit|exit|stop)(?:\s+now)?$/.test(norm)
  );
}

export function parseWakePhrase(text: string): {
  matched: boolean;
  prompt: string;
} {
  const trimmed = text.trim();
  const match = trimmed.match(
    /^(?:(?:hey|hello|hi|ok|okay)[\s,]+)?alfred\b[\s,:\-]*(.*)$/i,
  );
  if (!match) {
    return {matched: false, prompt: trimmed};
  }
  return {matched: true, prompt: (match[1] ?? '').trim()};
}

// Known Google Android TTS male voice fragments (heuristically preferred if installed on device)
const MALE_VOICE_HINTS = [
  '-end-', '-ene-', '-iom-', '-iol-', '-tpd-', '-rjs-', '-gbd-',
  '-tac-', '-tad-', '-hid-', '-hie-', 'male',
];

export const LANGUAGES: {code: AppLanguage; label: string; locale: string}[] = [
  {code: 'en', label: 'English', locale: 'en-IN'},
  {code: 'ta', label: 'Tamil', locale: 'ta-IN'},
  {code: 'hi', label: 'Hindi', locale: 'hi-IN'},
];

export interface TtsEngineInfo {
  name: string;
  label: string;
  default: boolean;
}

export interface TtsVoiceInfo {
  id: string;
  name: string;
  language: string;
  quality: number;
  latency: number;
  networkConnectionRequired: boolean;
  notInstalled: boolean;
}

export interface VoiceInspection {
  initialized: boolean;
  engines: TtsEngineInfo[];
  activeEngine: TtsEngineInfo | null;
  voicesForLanguage: TtsVoiceInfo[];
  allInstalledVoicesCount: number;
  missingLanguageVoice: boolean;
}

const PREVIEW_SAMPLES: Record<AppLanguage, string> = {
  en: 'Hello, I am Alfred. Ready whenever you are.',
  ta: 'வணக்கம், நான் ஆல்பிரட். உங்களுக்கு என்ன உதவி வேண்டும்?',
  hi: 'नमस्ते, मैं अल्फ्रेड हूँ। बताइए मैं आपकी क्या मदद कर सकता हूँ?',
};

let ttsReadyPromise: Promise<boolean> | null = null;
let activeSpeechId = 0;
let activeWaiterResolve: ((completed: boolean) => void) | null = null;

function resolveActiveWaiter(completed: boolean): void {
  const resolve = activeWaiterResolve;
  activeWaiterResolve = null;
  if (resolve) resolve(completed);
}

async function cancelOngoingPlayback(): Promise<void> {
  resolveActiveWaiter(false);
  await Promise.all([
    stopAudioPlayback(),
    Tts.stop().catch(() => {}),
  ]);
}

export function localeFor(lang: AppLanguage): string {
  return LANGUAGES.find(l => l.code === lang)?.locale ?? 'en-IN';
}

export function cleanTextForSpeech(text: string): string {
  return text
    .replace(/```[\s\S]*?```/g, ' Code block omitted. ')
    .replace(/[*_`#>~]/g, '')
    .replace(/^\s*[-•]\s+/gm, '')
    .replace(/\n+/g, '. ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 3800);
}

export async function ensureMicPermission(): Promise<boolean> {
  if (Platform.OS !== 'android') return true;
  const granted = await PermissionsAndroid.request(
    PermissionsAndroid.PERMISSIONS.RECORD_AUDIO,
    {
      title: 'Microphone permission',
      message: 'Alfred needs microphone access for push-to-talk voice input.',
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

async function ensureTtsReady(): Promise<boolean> {
  if (!ttsReadyPromise) {
    ttsReadyPromise = Tts.getInitStatus()
      .then(() => true)
      .catch(() => {
        ttsReadyPromise = null;
        return false;
      });
  }
  return ttsReadyPromise;
}

function normalizeVoice(raw: unknown): TtsVoiceInfo | null {
  if (!raw || typeof raw !== 'object') return null;
  const obj = raw as Record<string, unknown>;
  const id = typeof obj.id === 'string' ? obj.id : String(obj.name ?? '');
  const language = typeof obj.language === 'string' ? obj.language : '';
  if (!id || !language) return null;
  return {
    id,
    name: typeof obj.name === 'string' ? obj.name : id,
    language,
    quality: typeof obj.quality === 'number' ? obj.quality : 300,
    latency: typeof obj.latency === 'number' ? obj.latency : 300,
    networkConnectionRequired: Boolean(obj.networkConnectionRequired),
    notInstalled: Boolean(obj.notInstalled),
  };
}

export function matchVoicesForLanguage(
  voices: TtsVoiceInfo[],
  lang: AppLanguage,
): TtsVoiceInfo[] {
  const targetLocale = localeFor(lang).toLowerCase();
  const baseLang = lang.toLowerCase();
  const installed = voices.filter(v => !v.notInstalled);

  const matched = installed.filter(v => {
    const vl = v.language.toLowerCase();
    return vl === targetLocale || vl.startsWith(`${baseLang}-`) || vl === baseLang;
  });

  // Sort: exact locale match first, then offline ready, then male voice hint, then quality
  return matched.sort((a, b) => {
    const aExact = a.language.toLowerCase() === targetLocale ? 1 : 0;
    const bExact = b.language.toLowerCase() === targetLocale ? 1 : 0;
    if (aExact !== bExact) return bExact - aExact;

    const aLocal = a.networkConnectionRequired ? 0 : 1;
    const bLocal = b.networkConnectionRequired ? 0 : 1;
    if (aLocal !== bLocal) return bLocal - aLocal;

    const aMale = MALE_VOICE_HINTS.some(h => a.id.toLowerCase().includes(h)) ? 1 : 0;
    const bMale = MALE_VOICE_HINTS.some(h => b.id.toLowerCase().includes(h)) ? 1 : 0;
    if (aMale !== bMale) return bMale - aMale;

    if (a.quality !== b.quality) return b.quality - a.quality;
    return a.id.localeCompare(b.id);
  });
}

export function formatVoiceLabel(voice: TtsVoiceInfo): string {
  const qualityLabel =
    voice.quality >= 500
      ? 'High'
      : voice.quality >= 400
        ? 'Enhanced'
        : 'Standard';
  const mode = voice.networkConnectionRequired ? 'Online' : 'Offline';
  const shortId = voice.id
    .replace(/-network$|-local$/i, '')
    .replace(new RegExp(`^${voice.language}-`, 'i'), '');
  return `${voice.language} • ${shortId} (${qualityLabel}, ${mode})`;
}

export async function inspectTtsCapabilities(
  lang: AppLanguage,
): Promise<VoiceInspection> {
  const initialized = await ensureTtsReady();
  if (!initialized) {
    return {
      initialized: false,
      engines: [],
      activeEngine: null,
      voicesForLanguage: [],
      allInstalledVoicesCount: 0,
      missingLanguageVoice: true,
    };
  }

  const [rawEngines, rawVoices] = await Promise.all([
    Tts.engines().catch(() => [] as unknown[]),
    Tts.voices().catch(() => [] as unknown[]),
  ]);

  const engines: TtsEngineInfo[] = [];
  if (Array.isArray(rawEngines)) {
    for (const item of rawEngines) {
      if (!item || typeof item !== 'object') continue;
      const rec = item as Record<string, unknown>;
      const name = String(rec.name ?? '');
      if (!name) continue;
      engines.push({
        name,
        label: String(rec.label ?? name),
        default: Boolean(rec.default),
      });
    }
  }

  const allVoices: TtsVoiceInfo[] = Array.isArray(rawVoices)
    ? rawVoices.map(normalizeVoice).filter((v): v is TtsVoiceInfo => v !== null)
    : [];
  const allInstalled = allVoices.filter(v => !v.notInstalled);
  const forLang = matchVoicesForLanguage(allVoices, lang);

  return {
    initialized: true,
    engines,
    activeEngine: engines.find(e => e.default) ?? engines[0] ?? null,
    voicesForLanguage: forLang,
    allInstalledVoicesCount: allInstalled.length,
    missingLanguageVoice: forLang.length === 0,
  };
}

export async function requestInstallVoiceData(): Promise<boolean> {
  try {
    await ensureTtsReady();
    await Tts.requestInstallData();
    return true;
  } catch {
    return false;
  }
}

export async function applyTtsSelection(
  lang: AppLanguage,
  preferredVoiceId?: string,
  tone: VoiceTone = 'deep',
  speechRate = 1.0,
): Promise<{appliedVoiceId: string | null; fallbackUsed: boolean}> {
  const ready = await ensureTtsReady();
  if (!ready) {
    return {appliedVoiceId: null, fallbackUsed: true};
  }

  const inspection = await inspectTtsCapabilities(lang);
  const targetVoices = inspection.voicesForLanguage;
  const chosen =
    (preferredVoiceId
      ? targetVoices.find(v => v.id === preferredVoiceId)
      : undefined) ?? targetVoices[0];

  const preset = VOICE_TONE_PRESETS[tone] ?? VOICE_TONE_PRESETS.deep;
  const scaledRate = Math.max(
    0.25,
    Math.min(0.95, Math.round((preset.rate * speechRate + 1e-9) * 100) / 100),
  );
  await Tts.setDefaultRate(scaledRate).catch(() => {});
  await Tts.setDefaultPitch(preset.pitch).catch(() => {});

  if (chosen) {
    await Tts.setDefaultLanguage(chosen.language).catch(() => {});
    await Tts.setDefaultVoice(chosen.id).catch(() => {});
    return {appliedVoiceId: chosen.id, fallbackUsed: false};
  }

  // Graceful fallback if device has no installed voice for requested language
  await Tts.setDefaultLanguage(localeFor(lang)).catch(async () => {
    await Tts.setDefaultLanguage('en-US').catch(() => {});
  });
  return {appliedVoiceId: null, fallbackUsed: true};
}

export async function stopSpeaking(): Promise<void> {
  activeSpeechId += 1;
  await cancelOngoingPlayback();
}

export async function speak(
  text: string,
  lang: AppLanguage,
  preferredVoiceId?: string,
  tone: VoiceTone = 'standard',
  speechRate = 1.0,
): Promise<{started: boolean; fallbackUsed: boolean}> {
  const cleaned = cleanTextForSpeech(text);
  if (!cleaned) {
    return {started: false, fallbackUsed: false};
  }
  const runId = ++activeSpeechId;
  await cancelOngoingPlayback();
  if (runId !== activeSpeechId) {
    return {started: false, fallbackUsed: false};
  }

  const {fallbackUsed} = await applyTtsSelection(lang, preferredVoiceId, tone, speechRate);
  if (runId !== activeSpeechId) {
    return {started: false, fallbackUsed};
  }

  await Tts.speak(cleaned);
  return {started: true, fallbackUsed};
}

function speakWithDeviceAwait(
  cleaned: string,
  lang: AppLanguage,
  runId: number,
  preferredVoiceId?: string,
  tone: VoiceTone = 'deep',
  speechRate = 1.0,
): Promise<{started: boolean; completed: boolean; fallbackUsed: boolean}> {
  return new Promise(async resolve => {
    const {fallbackUsed} = await applyTtsSelection(lang, preferredVoiceId, tone, speechRate);
    if (runId !== activeSpeechId) {
      resolve({started: false, completed: false, fallbackUsed});
      return;
    }

    let settled = false;
    let finishSub: {remove?: () => void} | undefined;
    let cancelSub: {remove?: () => void} | undefined;
    let errorSub: {remove?: () => void} | undefined;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const cleanup = (completed: boolean) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      finishSub?.remove?.();
      cancelSub?.remove?.();
      errorSub?.remove?.();
      activeWaiterResolve = null;
      resolve({started: true, completed, fallbackUsed});
    };

    activeWaiterResolve = cleanup;
    finishSub = Tts.addEventListener('tts-finish', () => cleanup(true)) as unknown as
      | {remove?: () => void}
      | undefined;
    cancelSub = Tts.addEventListener('tts-cancel', () => cleanup(false)) as unknown as
      | {remove?: () => void}
      | undefined;
    errorSub = Tts.addEventListener('tts-error', () => cleanup(false)) as unknown as
      | {remove?: () => void}
      | undefined;

    const maxWaitMs = Math.max(12000, Math.min(90000, cleaned.length * 140));
    timer = setTimeout(() => cleanup(true), maxWaitMs);

    try {
      await Tts.speak(cleaned);
    } catch {
      cleanup(false);
    }
  });
}

export interface SpeakNaturalOptions {
  baseUrl?: string;
  token?: string;
  voiceSource?: VoiceSource;
  preferredVoiceId?: string;
  voiceTone?: VoiceTone;
  speechRate?: number;
  allowRemoteTts?: boolean;
}

export interface SpeakNaturalResult {
  started: boolean;
  completed: boolean;
  source: VoiceSource;
  voice?: string;
  fallbackUsed: boolean;
}

/**
 * Speaks with Alfred's Aura neural voice via `/api/v1/tts` or Android Native TTS
 * with configurable voice selection and speech rate.
 */
export async function speakNatural(
  text: string,
  lang: AppLanguage,
  options: SpeakNaturalOptions = {},
): Promise<SpeakNaturalResult> {
  const cleaned = cleanTextForSpeech(text);
  if (!cleaned) {
    return {started: false, completed: false, source: 'device', fallbackUsed: false};
  }
  const runId = ++activeSpeechId;
  await cancelOngoingPlayback();
  if (runId !== activeSpeechId) {
    return {started: false, completed: false, source: 'device', fallbackUsed: false};
  }

  const rate = options.speechRate ?? 1.0;
  const preferAura =
    options.allowRemoteTts !== false &&
    (options.voiceSource ?? 'aura') === 'aura' &&
    Boolean(options.baseUrl);
  if (preferAura && options.baseUrl) {
    try {
      const res =
        Math.abs(rate - 1.0) >= 0.01
          ? await synthesizeSpeech(options.baseUrl, cleaned, lang, options.token, 15000, rate)
          : await synthesizeSpeech(options.baseUrl, cleaned, lang, options.token);
      if (runId !== activeSpeechId) {
        return {started: false, completed: false, source: 'aura', voice: res.voice, fallbackUsed: false};
      }
      const finished = await playAudioBase64(res.audio_base64);
      if (finished || runId !== activeSpeechId) {
        return {
          started: true,
          completed: finished && runId === activeSpeechId,
          source: 'aura',
          voice: res.voice,
          fallbackUsed: false,
        };
      }
    } catch {
      if (runId !== activeSpeechId) {
        return {started: false, completed: false, source: 'aura', fallbackUsed: true};
      }
    }
  }

  const deviceRes = await speakWithDeviceAwait(
    cleaned,
    lang,
    runId,
    options.preferredVoiceId,
    options.voiceTone ?? 'deep',
    rate,
  );
  return {
    ...deviceRes,
    source: 'device',
  };
}

export async function previewVoice(
  lang: AppLanguage,
  voiceId?: string,
  tone: VoiceTone = 'standard',
  speechRate = 1.0,
): Promise<boolean> {
  const sample = PREVIEW_SAMPLES[lang] ?? PREVIEW_SAMPLES.en;
  const res = await speak(sample, lang, voiceId, tone, speechRate);
  return res.started;
}

export function subscribeTtsLifecycle(handlers: {
  onDone?: () => void;
}): () => void {
  const finishSub = Tts.addEventListener('tts-finish', () => {
    handlers.onDone?.();
  });
  const cancelSub = Tts.addEventListener('tts-cancel', () => {
    handlers.onDone?.();
  });
  const errorSub = Tts.addEventListener('tts-error', () => {
    handlers.onDone?.();
  });
  return () => {
    (finishSub as {remove?: () => void} | undefined)?.remove?.();
    (cancelSub as {remove?: () => void} | undefined)?.remove?.();
    (errorSub as {remove?: () => void} | undefined)?.remove?.();
  };
}
