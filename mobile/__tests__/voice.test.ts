jest.mock('react-native-tts', () => {
  const listeners: Record<string, Set<() => void>> = {};
  return {
    getInitStatus: jest.fn(() => Promise.resolve(true)),
    engines: jest.fn(() =>
      Promise.resolve([{name: 'com.google.android.tts', label: 'Google TTS', default: true}]),
    ),
    voices: jest.fn(() =>
    Promise.resolve([
      {
        id: 'en-in-x-enc-local',
        name: 'en-in-x-enc-local',
        language: 'en-IN',
        quality: 400,
        latency: 200,
        networkConnectionRequired: false,
        notInstalled: false,
      },
      {
        id: 'ta-in-x-tae-local',
        name: 'ta-in-x-tae-local',
        language: 'ta-IN',
        quality: 400,
        latency: 200,
        networkConnectionRequired: false,
        notInstalled: false,
      },
      {
        id: 'hi-in-not-installed',
        name: 'hi-in-not-installed',
        language: 'hi-IN',
        quality: 400,
        latency: 200,
        networkConnectionRequired: false,
        notInstalled: true,
      },
    ]),
  ),
    setDefaultLanguage: jest.fn(() => Promise.resolve()),
    setDefaultVoice: jest.fn(() => Promise.resolve()),
    setDefaultRate: jest.fn(() => Promise.resolve()),
    setDefaultPitch: jest.fn(() => Promise.resolve()),
    speak: jest.fn(() => {
      Promise.resolve().then(() => {
        listeners['tts-finish']?.forEach(cb => cb());
      });
      return Promise.resolve();
    }),
    stop: jest.fn(() => Promise.resolve()),
    addEventListener: jest.fn((event: string, cb: () => void) => {
      if (!listeners[event]) {
        listeners[event] = new Set();
      }
      listeners[event].add(cb);
      return {
        remove: jest.fn(() => {
          listeners[event]?.delete(cb);
        }),
      };
    }),
  };
});

jest.mock('@react-native-voice/voice', () => ({
  start: jest.fn(),
  stop: jest.fn(),
  destroy: jest.fn(),
  removeAllListeners: jest.fn(),
}));

jest.mock('../src/api', () => ({
  synthesizeSpeech: jest.fn(() =>
    Promise.resolve({audio_base64: 'UklGRg==', mime: 'audio/mpeg', voice: 'en-GB-RyanNeural'}),
  ),
}));

jest.mock('../src/actions', () => ({
  playAudioBase64: jest.fn(() => Promise.resolve(true)),
  stopAudioPlayback: jest.fn(() => Promise.resolve()),
}));

import Tts from 'react-native-tts';
import {playAudioBase64} from '../src/actions';
import {synthesizeSpeech} from '../src/api';
import {
  friendlySpeechError,
  inspectTtsCapabilities,
  isQuitCommand,
  matchVoicesForLanguage,
  parseWakePhrase,
  speak,
  speakNatural,
} from '../src/voice';

describe('voice inspection, aura TTS, and wake/quit parsing', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  test('inspectTtsCapabilities filters installed voice objects by locale', async () => {
    const ta = await inspectTtsCapabilities('ta');
    expect(ta.missingLanguageVoice).toBe(false);
    expect(ta.voicesForLanguage).toHaveLength(1);
    expect(ta.voicesForLanguage[0].id).toBe('ta-in-x-tae-local');

    const hi = await inspectTtsCapabilities('hi');
    expect(hi.missingLanguageVoice).toBe(true);
    expect(hi.voicesForLanguage).toHaveLength(0);
  });

  test('speakNatural uses backend Aura voice without robotic pitch-shift', async () => {
    const res = await speakNatural('Hello friend, good evening.', 'en', {
      baseUrl: 'http://192.168.1.8:8000',
      voiceSource: 'aura',
    });
    expect(synthesizeSpeech).toHaveBeenCalledWith(
      'http://192.168.1.8:8000',
      'Hello friend, good evening.',
      'en',
      undefined,
    );
    expect(playAudioBase64).toHaveBeenCalledWith('UklGRg==');
    expect(res.source).toBe('aura');
    expect(res.voice).toBe('en-GB-RyanNeural');
  });

  test('speak defaults to natural pitch 1.0 and strips markdown', async () => {
    await speak('**Hello** _friend_!', 'ta');
    expect(Tts.stop).toHaveBeenCalled();
    expect(Tts.setDefaultPitch).toHaveBeenCalledWith(1.0);
    expect(Tts.setDefaultLanguage).toHaveBeenCalledWith('ta-IN');
    expect(Tts.setDefaultVoice).toHaveBeenCalledWith('ta-in-x-tae-local');
    expect(Tts.speak).toHaveBeenCalledWith('Hello friend!');
  });

  test('isQuitCommand detects exit phrases and avoids false positives', () => {
    expect(isQuitCommand('Alfred quit now')).toBe(true);
    expect(isQuitCommand('Hey Alfred quit now!')).toBe(true);
    expect(isQuitCommand('quit now')).toBe(true);
    expect(isQuitCommand('I quit my old job today')).toBe(false);
  });

  test('parseWakePhrase handles Hey Alfred / Hello Alfred cleanly', () => {
    expect(parseWakePhrase('Hey Alfred what is the time')).toEqual({
      matched: true,
      prompt: 'what is the time',
    });
    expect(parseWakePhrase('Hello Alfred')).toEqual({
      matched: true,
      prompt: '',
    });
    expect(parseWakePhrase('open spotify')).toEqual({
      matched: false,
      prompt: 'open spotify',
    });
  });

  test('matchVoicesForLanguage sorts exact local voices first', () => {
    const ranked = matchVoicesForLanguage(
      [
        {
          id: 'en-us-net',
          name: 'en-us-net',
          language: 'en-US',
          quality: 500,
          latency: 300,
          networkConnectionRequired: true,
          notInstalled: false,
        },
        {
          id: 'en-in-loc',
          name: 'en-in-loc',
          language: 'en-IN',
          quality: 400,
          latency: 200,
          networkConnectionRequired: false,
          notInstalled: false,
        },
      ],
      'en',
    );
    expect(ranked[0].id).toBe('en-in-loc');
  });

  test('speakNatural applies selected native Android voice and tone when voiceSource is device', async () => {
    const res = await speakNatural('Testing native voice selection.', 'ta', {
      voiceSource: 'device',
      preferredVoiceId: 'ta-in-x-tae-local',
      voiceTone: 'deep',
    });
    expect(res.source).toBe('device');
    expect(Tts.setDefaultPitch).toHaveBeenCalledWith(0.8);
    expect(Tts.setDefaultRate).toHaveBeenCalledWith(0.46);
    expect(Tts.setDefaultVoice).toHaveBeenCalledWith('ta-in-x-tae-local');
    expect(Tts.speak).toHaveBeenCalledWith('Testing native voice selection.');
  });

  test('speakNatural scales rate safely for both Aura and Device speechRate and maps friendly STT errors', async () => {
    await speakNatural('Speed test aura', 'en', {
      baseUrl: 'http://192.168.1.8:8000',
      voiceSource: 'aura',
      speechRate: 1.15,
    });
    expect(synthesizeSpeech).toHaveBeenCalledWith(
      'http://192.168.1.8:8000',
      'Speed test aura',
      'en',
      undefined,
      15000,
      1.15,
    );

    await speakNatural('Speed test device', 'en', {
      voiceSource: 'device',
      voiceTone: 'standard',
      speechRate: 1.15,
    });
    expect(Tts.setDefaultRate).toHaveBeenCalledWith(0.58);

    expect(friendlySpeechError('No match found')).toContain('type your message');
    expect(friendlySpeechError('Insufficient permissions')).toContain('Microphone permission');
  });

  test('overlapping TTS requests interrupt previous speech cleanly without overlap', async () => {
    const p1 = speakNatural('First long response', 'en', {voiceSource: 'device'});
    const p2 = speakNatural('Second interrupting response', 'en', {voiceSource: 'device'});
    const [r1, r2] = await Promise.all([p1, p2]);
    expect(Tts.stop).toHaveBeenCalled();
    expect(r1.completed).toBe(false);
    expect(r2.completed).toBe(true);
  });
});
