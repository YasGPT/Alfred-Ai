/**
 * @format
 */

import React from 'react';
import ReactTestRenderer from 'react-test-renderer';
import App from '../App';

jest.mock('../src/api', () => ({
  checkHealth: jest.fn(() => Promise.resolve({status: 'ok', service: 'x'})),
  sendChat: jest.fn(() =>
    Promise.resolve({session_id: 's1', reply: 'hi', backend: 'test'}),
  ),
  ApiError: class ApiError extends Error {},
}));

jest.mock('../src/voice', () => ({
  LANGUAGES: [
    {code: 'en', label: 'English', locale: 'en-IN'},
    {code: 'ta', label: 'Tamil', locale: 'ta-IN'},
    {code: 'hi', label: 'Hindi', locale: 'hi-IN'},
  ],
  localeFor: jest.fn(() => 'en-IN'),
  ensureMicPermission: jest.fn(() => Promise.resolve(true)),
  initVoiceHandlers: jest.fn(),
  startListening: jest.fn(() => Promise.resolve()),
  stopListening: jest.fn(() => Promise.resolve()),
  destroyVoice: jest.fn(() => Promise.resolve()),
  speak: jest.fn(() => Promise.resolve()),
  stopSpeaking: jest.fn(() => Promise.resolve()),
  onTtsFinish: jest.fn(),
}));

test('renders correctly', async () => {
  await ReactTestRenderer.act(() => {
    ReactTestRenderer.create(<App />);
  });
});
