/**
 * @format
 */

import React from 'react';
import ReactTestRenderer from 'react-test-renderer';
import App from '../App';
import {DARK_THEME, LIGHT_THEME} from '../src/theme';
import {speakNatural} from '../src/voice';

jest.mock('react-native-safe-area-context', () => {
  const ReactActual = require('react');
  const {View} = require('react-native');
  const mockInsets = {top: 24, bottom: 16, left: 0, right: 0};
  return {
    SafeAreaProvider: ({children}: {children: React.ReactNode}) => (
      <View>{children}</View>
    ),
    SafeAreaView: View,
    useSafeAreaInsets: () => mockInsets,
  };
});

jest.mock('../src/api', () => ({
  checkHealth: jest.fn(() => Promise.resolve({status: 'ok', service: 'x'})),
  fetchChatHistory: jest.fn(() => Promise.resolve([])),
  fetchSessions: jest.fn(() =>
    Promise.resolve([
      {
        session_id: 's-hist-1',
        title: 'Python Async Help',
        pinned: true,
        mode: 'auto',
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        message_count: 2,
        preview: 'Use asyncio.gather cleanly.',
      },
    ]),
  ),
  updateSessionMeta: jest.fn(() => Promise.resolve(null)),
  deleteSessionRemote: jest.fn(() => Promise.resolve()),
  fetchCustomInstructions: jest.fn(() =>
    Promise.resolve({about_user: '', response_style: ''}),
  ),
  saveCustomInstructions: jest.fn(() =>
    Promise.resolve({about_user: '', response_style: ''}),
  ),
  fetchMemories: jest.fn(() => Promise.resolve([])),
  createMemory: jest.fn(() => Promise.resolve()),
  updateMemory: jest.fn(() => Promise.resolve()),
  deleteMemory: jest.fn(() => Promise.resolve()),
  sendChat: jest.fn(() =>
    Promise.resolve({session_id: 's1', reply: 'hi', backend: 'Gemini (test)', action: null}),
  ),
  streamChat: jest.fn(() =>
    Promise.resolve({
      session_id: 's1',
      reply: '```python\nprint("hi")\n```',
      backend: 'Gemini (test)',
      action: null,
      sources: [{title: 'Python Docs', url: 'https://docs.python.org', domain: 'docs.python.org'}],
      thinking: 'Evaluated code snippet.',
      thinking_seconds: 1.2,
    }),
  ),
  synthesizeSpeech: jest.fn(() =>
    Promise.resolve({audio_base64: 'AA==', mime: 'audio/mpeg', voice: 'en-GB-RyanNeural'}),
  ),
  clearRemoteSession: jest.fn(() => Promise.resolve()),
  ApiError: class MockApiError extends Error {
    status?: number;
    aborted: boolean;
    constructor(message: string, status?: number, aborted = false) {
      super(message);
      this.status = status;
      this.aborted = aborted;
    }
  },
}));

jest.mock('../src/actions', () => ({
  getInstalledCapabilities: jest.fn(() => Promise.resolve(['spotify', 'chrome'])),
  executeAlfredAction: jest.fn(() =>
    Promise.resolve({ok: true, status: 'opened', message: 'Opened app.'}),
  ),
  executeDialNumber: jest.fn(() =>
    Promise.resolve({ok: true, status: 'dialer_opened', message: 'Opened dialer.'}),
  ),
  resolveContactMatches: jest.fn(() => Promise.resolve({matches: []})),
  formatActionSummary: jest.fn(() => 'Action'),
  copyTextToClipboard: jest.fn(() => Promise.resolve(true)),
  playAudioBase64: jest.fn(() => Promise.resolve(true)),
  stopAudioPlayback: jest.fn(() => Promise.resolve()),
  quitToHome: jest.fn(() => Promise.resolve(true)),
  pickImageAttachment: jest.fn(() => Promise.resolve(null)),
  capturePhotoAttachment: jest.fn(() => Promise.resolve(null)),
  pickDocumentAttachment: jest.fn(() => Promise.resolve(null)),
}));

jest.mock('../src/voice', () => ({
  LANGUAGES: [
    {code: 'en', label: 'English', locale: 'en-IN'},
    {code: 'ta', label: 'Tamil', locale: 'ta-IN'},
    {code: 'hi', label: 'Hindi', locale: 'hi-IN'},
  ],
  VOICE_TONE_PRESETS: {
    deep: {label: 'Deep Male', pitch: 0.8, rate: 0.46},
    warm: {label: 'Warm Male', pitch: 0.88, rate: 0.48},
    standard: {label: 'Natural', pitch: 1.0, rate: 0.5},
  },
  SPEECH_RATE_PRESETS: [
    {value: 0.85, label: '0.85x'},
    {value: 1.0, label: '1.0x'},
    {value: 1.15, label: '1.15x'},
    {value: 1.3, label: '1.3x'},
  ],
  friendlySpeechError: jest.fn((m: string) => m || 'Speech error'),
  inspectTtsCapabilities: jest.fn(() =>
    Promise.resolve({
      initialized: true,
      engines: [{name: 'com.google.android.tts', label: 'Google TTS', default: true}],
      activeEngine: {name: 'com.google.android.tts', label: 'Google TTS', default: true},
      voicesForLanguage: [],
      allInstalledVoicesCount: 0,
      missingLanguageVoice: false,
    }),
  ),
  formatVoiceLabel: jest.fn((v: {id: string}) => v.id),
  requestInstallVoiceData: jest.fn(() => Promise.resolve(true)),
  localeFor: jest.fn(() => 'en-IN'),
  ensureMicPermission: jest.fn(() => Promise.resolve(true)),
  initVoiceHandlers: jest.fn(),
  startListening: jest.fn(() => Promise.resolve()),
  stopListening: jest.fn(() => Promise.resolve()),
  destroyVoice: jest.fn(() => Promise.resolve()),
  speak: jest.fn(() => Promise.resolve({started: true, fallbackUsed: false})),
  speakNatural: jest.fn(() =>
    Promise.resolve({
      started: true,
      completed: true,
      source: 'aura',
      voice: 'en-GB-RyanNeural',
      fallbackUsed: false,
    }),
  ),
  previewVoice: jest.fn(() => Promise.resolve(true)),
  stopSpeaking: jest.fn(() => Promise.resolve()),
  subscribeTtsLifecycle: jest.fn(() => () => {}),
  isQuitCommand: jest.fn((t: string) => /quit now/i.test(t)),
  parseWakePhrase: jest.fn((t: string) => ({matched: /^hey alfred/i.test(t), prompt: t})),
}));

function flattenText(
  node: ReactTestRenderer.ReactTestRendererJSON | ReactTestRenderer.ReactTestRendererJSON[] | null,
): string {
  if (!node) return '';
  if (Array.isArray(node)) return node.map(flattenText).join(' ');
  const kids = (node.children || [])
    .map(c => (typeof c === 'string' ? c : flattenText(c)))
    .join(' ');
  return kids;
}

test('renders clean ChatGPT layout without API key inputs, supports New Chat reset, and keeps text silent', async () => {
  jest.useFakeTimers({
    doNotFake: ['nextTick', 'setImmediate', 'queueMicrotask'],
  });
  let tree: ReactTestRenderer.ReactTestRenderer | null = null;
  try {
    await ReactTestRenderer.act(async () => {
      tree = ReactTestRenderer.create(<App />);
    });
    const text = flattenText(tree!.toJSON());
    expect(text).toContain('Alfred');
    expect(text).toContain('AI Assistant');
    expect(text).toContain('Designed by Yas');
    expect(text).toContain('Brainstorm ideas');
    expect(text).toContain('Explain a concept');
    expect(text).not.toContain('Gemini (test)');
    expect(text).not.toContain('Gemini API Key');
    expect(text).not.toContain('Direct (No Laptop)');

    expect(DARK_THEME.bg).toBe('#000000');
    expect(LIGHT_THEME.bg).toBe('#FFFFFF');
    expect(JSON.stringify(DARK_THEME)).not.toMatch(/#7C68EE/i);
    expect(JSON.stringify(LIGHT_THEME)).not.toMatch(/#7C68EE/i);

    const analyzeNode = tree!.root.find(
      n => n.props?.onPress && flattenText(n as never).includes('Analyze a topic'),
    );
    await ReactTestRenderer.act(async () => {
      await analyzeNode.props.onPress();
    });
    expect(speakNatural).not.toHaveBeenCalled();

    const textInput = tree!.root.find(
      n => n.props?.placeholder === 'Message Alfred...',
    );
    await ReactTestRenderer.act(async () => {
      textInput.props.onChangeText('Hello Alfred');
    });
    const sendBtn = tree!.root.find(
      n => n.props?.accessibilityLabel === 'Send message',
    );
    expect(sendBtn).toBeTruthy();

    const newChatBtn = tree!.root.find(
      n => n.props?.accessibilityLabel === 'New chat',
    );
    await ReactTestRenderer.act(async () => {
      await newChatBtn.props.onPress();
    });
    const afterReset = flattenText(tree!.toJSON());
    expect(afterReset).toContain('New chat');

    // Open Settings modal and verify native TTS controls, Speech Speed, and Memory UI render cleanly
    const settingsBtn = tree!.root.find(
      n => n.props?.accessibilityLabel === 'Open settings',
    );
    await ReactTestRenderer.act(async () => {
      settingsBtn.props.onPress();
    });
    const settingsText = flattenText(tree!.toJSON());
    expect(settingsText).toContain('Speech Speed');
    expect(settingsText).toContain('0.85x');
    expect(settingsText).toContain('Personal & Contextual Memories');
    expect(settingsText).toContain('Custom Instructions');

    // Close settings and test History Drawer + Attachments & Tools sheet
    const cancelSettings = tree!.root.find(
      n => n.props?.onPress && flattenText(n as never).trim() === 'Cancel',
    );
    await ReactTestRenderer.act(async () => {
      cancelSettings.props.onPress();
    });

    const historyBtn = tree!.root.find(
      n => n.props?.accessibilityLabel === 'Open chat history',
    );
    await ReactTestRenderer.act(async () => {
      await historyBtn.props.onPress();
    });
    const drawerText = flattenText(tree!.toJSON());
    expect(drawerText).toContain('Python Async Help');
    expect(drawerText).toContain('Private Chat');

    const attachBtn = tree!.root.find(
      n => n.props?.accessibilityLabel === 'Attachments and tools',
    );
    await ReactTestRenderer.act(async () => {
      attachBtn.props.onPress();
    });
    const attachText = flattenText(tree!.toJSON());
    expect(attachText).toContain('Attach & Tools');
    expect(attachText).toContain('File / PDF');
  } finally {
    await ReactTestRenderer.act(async () => {
      jest.runOnlyPendingTimers();
    });
    if (tree) {
      await ReactTestRenderer.act(async () => {
        tree!.unmount();
      });
    }
    jest.clearAllTimers();
    jest.useRealTimers();
  }
}, 20000);
