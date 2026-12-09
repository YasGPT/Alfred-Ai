jest.mock('react-native', () => ({
  Platform: {OS: 'android'},
  Linking: {
    openSettings: jest.fn(() => Promise.resolve()),
    openURL: jest.fn(() => Promise.resolve()),
  },
  PermissionsAndroid: {
    PERMISSIONS: {READ_CONTACTS: 'android.permission.READ_CONTACTS'},
    RESULTS: {GRANTED: 'granted'},
    check: jest.fn(() => Promise.resolve(true)),
    request: jest.fn(() => Promise.resolve('granted')),
  },
  NativeModules: {
    AlfredActions: {
      openApp: jest.fn((appId: string) =>
        Promise.resolve(
          appId === 'youtube'
            ? {ok: true, status: 'opened', message: 'Opened youtube.'}
            : {ok: false, status: 'not_installed', message: `${appId} is not installed.`},
        ),
      ),
      playMusic: jest.fn(() =>
        Promise.resolve({ok: true, status: 'search_opened', message: 'Opened search.'}),
      ),
      setTimer: jest.fn((secs: number, label: string | null) =>
        Promise.resolve({ok: true, status: 'timer_opened', message: `Timer ${secs}s ${label ?? ''}`}),
      ),
      setReminder: jest.fn((title: string, time24h: string) =>
        Promise.resolve({ok: true, status: 'reminder_opened', message: `Reminder ${title} at ${time24h}`}),
      ),
    },
  },
}));

import AsyncStorage from '@react-native-async-storage/async-storage';
import {NativeModules} from 'react-native';
import {executeAlfredAction} from '../src/actions';
import {ApiError, fetchChatHistory, sendChat} from '../src/api';
import {DEFAULT_BACKEND_URL} from '../src/backendConfig';
import {
  clearCachedMessages,
  loadBaseUrl,
  loadCachedMessages,
  saveBaseUrl,
  saveCachedMessages,
} from '../src/storage';

describe('Mobile scenario coverage: app launch, timer/reminder, network drop, and chat cache', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  test('dispatches Android open_app, set_timer, and set_reminder cleanly and reports not_installed honestly', async () => {
    const okApp = await executeAlfredAction({type: 'open_app', app: 'youtube'});
    expect(okApp.ok).toBe(true);
    expect(NativeModules.AlfredActions.openApp).toHaveBeenCalledWith('youtube');

    const missingApp = await executeAlfredAction({type: 'open_app', app: 'spotify'});
    expect(missingApp.ok).toBe(false);
    expect(missingApp.status).toBe('not_installed');

    const timerRes = await executeAlfredAction({
      type: 'set_timer',
      duration_seconds: 300,
      label: 'Study',
    });
    expect(timerRes.ok).toBe(true);
    expect(NativeModules.AlfredActions.setTimer).toHaveBeenCalledWith(300, 'Study');

    const remRes = await executeAlfredAction({
      type: 'set_reminder',
      title: 'Study Java',
      time_24h: '20:00',
    });
    expect(remRes.ok).toBe(true);
    expect(NativeModules.AlfredActions.setReminder).toHaveBeenCalledWith(
      'Study Java',
      '20:00',
      null,
    );
  });

  test('handles Wi-Fi/network disconnection and empty replies gracefully without crashing', async () => {
    const origFetch = globalThis.fetch;
    globalThis.fetch = jest.fn(() =>
      Promise.reject(new Error('Network request failed')),
    ) as unknown as typeof fetch;
    try {
      await expect(sendChat('http://127.0.0.1:8000', 'hi', null)).rejects.toThrow(ApiError);
      // History restore silently returns [] rather than crashing when backend unreachable
      await expect(fetchChatHistory('http://127.0.0.1:8000', 's1')).resolves.toEqual([]);
    } finally {
      globalThis.fetch = origFetch;
    }
  });

  test('persists and clears local cached chat messages safely across offline restarts', async () => {
    await saveCachedMessages('sess-1', [
      {id: 'm1', role: 'user', text: 'Explain Java collections'},
      {id: 'm2', role: 'assistant', text: 'List, Set, and Map are the core interfaces.'},
    ]);
    const loaded = await loadCachedMessages('sess-1');
    expect(loaded).toHaveLength(2);
    expect(loaded[1].text).toContain('List, Set');

    await clearCachedMessages('sess-1');
    expect(await loadCachedMessages('sess-1')).toEqual([]);
  });

  test('clears stale saved AsyncStorage backend URL and avoids pinning default URL', async () => {
    await AsyncStorage.setItem('alfred.baseUrl', 'http://192.168.0.114:8000');
    await expect(loadBaseUrl()).resolves.toBe(DEFAULT_BACKEND_URL);
    expect(AsyncStorage.removeItem).toHaveBeenCalledWith('alfred.baseUrl');

    // Saving the current default URL must not lock it as a permanent override
    await saveBaseUrl(DEFAULT_BACKEND_URL);
    expect(AsyncStorage.removeItem).toHaveBeenCalledWith('alfred.baseUrl');

    // Custom URL override (e.g. cloud HTTPS URL) is still preserved cleanly
    await saveBaseUrl('https://alfred-cloud.example.com/');
    await expect(loadBaseUrl()).resolves.toBe('https://alfred-cloud.example.com');
  });
});
